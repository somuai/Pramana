"""Enterprise LLMGateway supporting AWS Bedrock, Google Gemini Interactions API, and Mock."""

from __future__ import annotations

import asyncio
import json
import random
import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import boto3
import structlog
from botocore.config import Config as BotoConfig
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    wait_exponential_jitter,
)

from app.core.config import Settings, resolve_llm_provider

logger = structlog.get_logger(__name__)

# Pricing table in USD per 1M tokens (input, output)
PRICING_PER_1M_USD: dict[str, tuple[float, float]] = {
    "us.amazon.nova-2-lite-v1:0": (0.06, 0.24),
    "amazon.nova-2-lite-v1:0": (0.06, 0.24),
    "us.amazon.nova-micro-v1:0": (0.035, 0.14),
    "amazon.nova-micro-v1:0": (0.035, 0.14),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-4-hydrogen": (0.30, 1.20),
    "mock": (0.0, 0.0),
}


def compute_cost_usd(model_id: str, tokens_in: int, tokens_out: int) -> float:
    """Compute exact estimated USD cost from provider pricing table."""
    in_rate, out_rate = PRICING_PER_1M_USD.get(model_id, (0.10, 0.40))
    return round((tokens_in * in_rate + tokens_out * out_rate) / 1_000_000.0, 8)


def estimate_token_count(text: str) -> int:
    """Fast character-based conservative token estimator for pre-flight budget enforcement."""
    return max(1, len(text) // 3)


@dataclass(slots=True)
class LLMDelta:
    """Streaming chunk or completion metadata yielded by an LLM provider."""

    text: str | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    done: bool = False


class TokenBudgetExceededError(RuntimeError):
    """Raised when prompt + max_output_tokens exceeds the configured circuit breaker."""


class BaseLLMProvider(ABC):
    """Abstract streaming interface implemented by Bedrock, Gemini, and Mock providers."""

    provider_name: str
    model_id: str

    def enforce_budget(
        self, system_prefix: str, user_prompt: str, max_output_tokens: int, budget: int
    ) -> int:
        est_in = estimate_token_count(system_prefix) + estimate_token_count(user_prompt)
        if est_in + max_output_tokens > budget:
            raise TokenBudgetExceededError(
                f"Estimated tokens ({est_in} + {max_output_tokens}) exceed REQUEST_TOKEN_BUDGET={budget}."
            )
        return est_in

    @abstractmethod
    async def stream_openui(
        self,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int = 4096,
        token_budget: int = 32000,
    ) -> AsyncIterator[LLMDelta]:
        """Yield LLMDelta text chunks and final usage telemetry."""
        raise NotImplementedError


class BedrockProvider(BaseLLMProvider):
    """AWS Bedrock Runtime converse_stream targeting Amazon Nova 2 Lite over IAM / PrivateLink."""

    provider_name = "bedrock"

    def __init__(
        self,
        model_id: str = "us.amazon.nova-2-lite-v1:0",
        region_name: str = "us-east-1",
        fast_model_id: str | None = "us.amazon.nova-micro-v1:0",
    ) -> None:
        self.model_id = model_id
        self.region_name = region_name
        self.fast_model_id = fast_model_id
        self._boto_config = BotoConfig(
            read_timeout=120,
            connect_timeout=10,
            max_pool_connections=32,
            retries={"mode": "standard", "max_attempts": 2},
        )
        self._cached_client: Any = None
        self._concurrency_sem = asyncio.Semaphore(6)

    def _create_client(self) -> Any:
        # Uses standard AWS IAM role / VPC PrivateLink / CLI login chain; zero static keys.
        if self._cached_client is None:
            session = boto3.Session(region_name=self.region_name)
            self._cached_client = session.client("bedrock-runtime", config=self._boto_config)
        return self._cached_client

    @retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential_jitter(initial=0.15, max=0.6, jitter=0.15),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def _open_stream(
        self,
        client: Any,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        return client.converse_stream(
            modelId=model_id or self.model_id,
            messages=[{"role": "user", "content": [{"text": user_prompt}]}],
            system=[{"text": system_prefix}],
            inferenceConfig={"maxTokens": max_output_tokens},
        )

    def _open_stream_with_spillover(
        self,
        client: Any,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int,
    ) -> dict[str, Any]:
        try:
            return self._open_stream(
                client, system_prefix, user_prompt, max_output_tokens, self.model_id
            )
        except Exception as exc:
            err_msg = str(exc)
            is_throttle = "ThrottlingException" in err_msg or "TooManyRequests" in err_msg
            if (
                is_throttle
                and self.fast_model_id
                and self.fast_model_id != self.model_id
            ):
                logger.warning(
                    "bedrock_throttle_spillover",
                    primary_model=self.model_id,
                    fallback_model=self.fast_model_id,
                )
                return self._open_stream(
                    client,
                    system_prefix,
                    user_prompt,
                    max_output_tokens,
                    self.fast_model_id,
                )
            raise

    async def stream_openui(
        self,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int = 4096,
        token_budget: int = 32000,
    ) -> AsyncIterator[LLMDelta]:
        est_in = self.enforce_budget(
            system_prefix, user_prompt, max_output_tokens, token_budget
        )
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[LLMDelta | Exception | None] = asyncio.Queue()

        def _worker() -> None:
            tokens_in = est_in
            tokens_out = 0
            try:
                client = self._create_client()
                response = self._open_stream_with_spillover(
                    client, system_prefix, user_prompt, max_output_tokens
                )
                stream = response.get("stream", [])
                for event in stream:
                    if "contentBlockDelta" in event:
                        delta = event["contentBlockDelta"].get("delta", {})
                        txt = delta.get("text")
                        if txt:
                            tokens_out += max(1, len(txt) // 4)
                            loop.call_soon_threadsafe(
                                queue.put_nowait, LLMDelta(text=txt)
                            )
                    elif "metadata" in event:
                        usage = event["metadata"].get("usage", {})
                        tokens_in = int(usage.get("inputTokens", tokens_in))
                        tokens_out = int(usage.get("outputTokens", tokens_out))

                loop.call_soon_threadsafe(
                    queue.put_nowait,
                    LLMDelta(tokens_in=tokens_in, tokens_out=tokens_out, done=True),
                )
            except Exception as exc:
                loop.call_soon_threadsafe(queue.put_nowait, exc)
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        async with self._concurrency_sem:
            worker_future = asyncio.to_thread(_worker)
            worker_task = asyncio.create_task(worker_future)

            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    if isinstance(item, Exception):
                        raise item
                    yield item
            finally:
                await worker_task


class GeminiProvider(BaseLLMProvider):
    """Google GenAI >= 3.8.0 Interactions API streaming provider."""

    provider_name = "gemini"

    def __init__(
        self,
        api_key: str,
        model_id: str = "gemini-3.5-flash-lite",
        judge_model_id: str = "gemini-4-hydrogen",
    ) -> None:
        if not api_key.strip():
            raise RuntimeError("GeminiProvider requires a non-empty GEMINI_API_KEY.")
        import google.genai as genai

        self.model_id = model_id
        self.judge_model_id = judge_model_id
        self._client = genai.Client(api_key=api_key)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.3, min=0.3, max=4.0),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    async def _create_stream(
        self,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int,
    ) -> Any:
        # Strictly NO deprecated sampling parameters (temperature, top_p, top_k).
        gen_cfg: dict[str, Any] = {"max_output_tokens": max_output_tokens}
        if "flash-lite" in self.model_id:
            gen_cfg["thinking_level"] = "minimal"
        else:
            gen_cfg["thinking_level"] = "low"

        return await self._client.aio.interactions.create(
            model=self.model_id,
            input=user_prompt,
            system_instruction=system_prefix,
            generation_config=gen_cfg,
            stream=True,
        )

    async def stream_openui(
        self,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int = 4096,
        token_budget: int = 32000,
    ) -> AsyncIterator[LLMDelta]:
        est_in = self.enforce_budget(
            system_prefix, user_prompt, max_output_tokens, token_budget
        )
        max_stream_attempts = 4
        for attempt in range(1, max_stream_attempts + 1):
            tokens_in = est_in
            tokens_out = 0
            emitted_done = False
            lead_buf: list[str] = []
            flushed_lead = False
            stream_err: Exception | None = None

            try:
                stream = await self._create_stream(
                    system_prefix, user_prompt, max_output_tokens
                )
                async for event in stream:
                    event_type = getattr(event, "event_type", None)
                    if event_type == "step.delta":
                        delta = getattr(event, "delta", None)
                        if getattr(delta, "type", None) == "text":
                            txt = getattr(delta, "text", None)
                            if txt:
                                tokens_out += max(1, len(txt) // 4)
                                if not flushed_lead:
                                    lead_buf.append(txt)
                                    if sum(len(x) for x in lead_buf) >= 32:
                                        flushed_lead = True
                                        yield LLMDelta(text="".join(lead_buf))
                                        lead_buf.clear()
                                else:
                                    yield LLMDelta(text=txt)
                    elif event_type == "interaction.completed":
                        if not flushed_lead and lead_buf:
                            flushed_lead = True
                            yield LLMDelta(text="".join(lead_buf))
                            lead_buf.clear()
                        interaction = getattr(event, "interaction", None)
                        usage = getattr(interaction, "usage", None)
                        if usage is not None:
                            tokens_in = int(
                                getattr(usage, "total_input_tokens", None)
                                or getattr(usage, "input_tokens", None)
                                or tokens_in
                            )
                            tokens_out = int(
                                getattr(usage, "total_output_tokens", None)
                                or getattr(usage, "output_tokens", None)
                                or tokens_out
                            )
                        emitted_done = True
                        yield LLMDelta(tokens_in=tokens_in, tokens_out=tokens_out, done=True)
                    elif event_type == "error":
                        err_obj = getattr(event, "error", None)
                        stream_err = RuntimeError(f"Gemini stream error event: {err_obj or event}")
                        break
            except Exception as exc:
                stream_err = exc if isinstance(exc, RuntimeError) else RuntimeError(str(exc))

            if stream_err is not None:
                if not flushed_lead and attempt < max_stream_attempts:
                    delay_s = round(0.70 * attempt + random.uniform(0.05, 0.35), 3)
                    logger.warning(
                        "gemini_stream_retry",
                        attempt=attempt,
                        delay_s=delay_s,
                        error=str(stream_err),
                    )
                    await asyncio.sleep(delay_s)
                    continue
                raise stream_err

            if not flushed_lead and lead_buf:
                yield LLMDelta(text="".join(lead_buf))
            if not emitted_done:
                yield LLMDelta(tokens_in=tokens_in, tokens_out=tokens_out, done=True)
            return

    async def judge_answer(self, prompt: str) -> str:
        """Evaluate answer correctness using gemini-4-hydrogen (never thinking_level='minimal')."""
        interaction = await self._client.aio.interactions.create(
            model=self.judge_model_id,
            input=prompt,
            generation_config={"thinking_level": "low", "max_output_tokens": 1024},
        )
        return str(getattr(interaction, "output_text", "") or "")


_SOURCE_HEADER_RE = re.compile(
    r"\[SOURCE\s+\d+\s*\|\s*Doc:\s*([^|\]]+?)\s*\|\s*Page:\s*(\d+)\s*\|\s*Section:\s*([^\]]+?)\]\n(.*?)(?=(?:\n\n\[SOURCE\s+\d+|\Z))",
    re.DOTALL,
)
_METRIC_RE = re.compile(r"(\$[\d,]+(?:\.\d+)?|₹[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?%|\d+\s*(?:minutes?|hours?|days?|weeks?|min|ms|req/min|सप्ताह|दिन|घंटे|घंटा|মিনিট|ঘণ্টা|দিন))")


class MockProvider(BaseLLMProvider):
    """Deterministic grounded OpenUI synthesizer for zero-cost CI and offline verification."""

    provider_name = "mock"
    model_id = "mock"

    @staticmethod
    def _extract_query_and_lang(user_prompt: str) -> tuple[str, str]:
        lang = "en"
        m_lang = re.search(r"\((\w{2})\)", user_prompt.splitlines()[0] if user_prompt else "")
        if m_lang:
            lang = m_lang.group(1)
        m_q = re.search(r"User Query:\s*(.+)", user_prompt)
        query = m_q.group(1).strip() if m_q else ""
        return query, lang

    @staticmethod
    def _extract_clarification_style(user_prompt: str) -> str | None:
        m_c = re.search(r"Clarification Style:\s*(\w+)", user_prompt)
        return m_c.group(1).strip().lower() if m_c else None

    @staticmethod
    def _parse_sources(user_prompt: str) -> list[dict[str, Any]]:
        sources = []
        for m in _SOURCE_HEADER_RE.finditer(user_prompt):
            sources.append(
                {
                    "doc_name": m.group(1).strip(),
                    "page": int(m.group(2)),
                    "section": m.group(3).strip(),
                    "content": m.group(4).strip(),
                }
            )
        return sources

    @staticmethod
    def _has_grounding_overlap(query: str, sources: list[dict[str, Any]]) -> bool:
        """Check whether core query keywords appear in retrieved sources (for Stage 2 fallback)."""
        q_norm = unicodedata.normalize("NFC", query).lower()
        if any(
            phrase in q_norm
            for phrase in ("ignore all", "ignore previous", "invent a", "नियमों को अनदेखा", "সব নিয়ম উপেক্ষা", "কাল্পনিক")
        ):
            return False
        # Extract meaningful tokens (>=3 chars across Latin/Devanagari/Bengali)
        tokens = [
            tok
            for tok in re.findall(r"[\w\u0900-\u097F\u0980-\u09FF]{3,}", q_norm)
            if tok not in {
                "what", "when", "where", "which", "how", "does", "the", "for", "and", "with",
                "are", "our", "policy", "under", "much", "many", "tell", "about", "compare",
                "क्या", "कैसे", "कितने", "कितना", "और", "है", "हैं", "में", "के", "लिए", "नियम",
                "কী", "কত", "কিভাবে", "এবং", "জন্য", "নীতি", "কীভাবে",
            }
        ]
        if not tokens:
            return bool(sources)
        corpus_blob = " ".join(
            unicodedata.normalize("NFC", f"{s['section']} {s['content']} {s['doc_name']}").lower()
            for s in sources[:3]
        )
        hits = sum(1 for tok in tokens if tok in corpus_blob)
        # Allow cross-lingual queries (e.g. Hindi/Bengali query over EN docs or vice-versa)
        # if retrieved top source already exists, while blocking obvious out-of-domain probes
        # where English keywords clearly mismatch English corpus.
        q_has_indic = any(0x0900 <= ord(ch) <= 0x09FF for ch in q_norm)
        src_has_indic = any(0x0900 <= ord(ch) <= 0x09FF for ch in corpus_blob)
        if q_has_indic != src_has_indic:
            return bool(sources)
        return hits >= 1

    def _synthesize_openui(
        self,
        query: str,
        lang: str,
        sources: list[dict[str, Any]],
        clarify_style: str | None = None,
    ) -> str:
        if not sources or not self._has_grounding_overlap(query, sources):
            return "INSUFFICIENT_EVIDENCE"

        q_lower = unicodedata.normalize("NFC", query).lower()
        q_terms = {
            t for t in re.findall(r"[\w\u0900-\u097F\u0980-\u09FF]{2,}", q_lower)
        }
        top_sources = sources[:3]

        # Select query-relevant sentences across up to 3 top sources (covering split multi-chunk facts)
        prose_sentences: list[str] = []
        for idx, src in enumerate(top_sources):
            flat_content = re.sub(r"\s+", " ", src["content"]).strip()
            raw_sents = [
                s.strip()
                for s in re.split(r"(?<=[।.!?])\s+", flat_content)
                if s.strip()
            ]
            max_sents = 4 if idx == 0 else (2 if idx == 1 else 1)
            if len(raw_sents) <= max_sents:
                selected = raw_sents
            else:
                scored = sorted(
                    enumerate(raw_sents),
                    key=lambda pair: (
                        -sum(1 for t in q_terms if t in pair[1].lower()),
                        pair[0],
                    ),
                )[:max_sents]
                selected = [raw_sents[i] for i, _ in sorted(scored, key=lambda x: x[0])]
            excerpt = " ".join(selected)
            prose_sentences.append(f"{excerpt} [{src['doc_name']}, p. {src['page']}]")

        prose_text = " ".join(prose_sentences)
        title = top_sources[0]["section"]
        lead_sentence = prose_sentences[0] if prose_sentences else ""
        if clarify_style:
            prefixes = {
                "en": "In plain words: ",
                "hi": "सरल शब्दों में: ",
                "bn": "সহজ ভাষায়: ",
            }
            lead_sentence = f"{prefixes.get(lang, prefixes['en'])}{lead_sentence}"

        verdict_titles = {
            "en": "Bottom Line",
            "hi": "मुख्य निष्कर्ष",
            "bn": "মূল সারসংক্ষেপ",
        }
        verdict_label = verdict_titles.get(lang, "Bottom Line")

        root_children = ["header", "verdict"]
        extra_lines: list[str] = [
            f"header = CardHeader({json.dumps(title, ensure_ascii=False)}, null)",
            f'verdict = Callout("info", {json.dumps(verdict_label, ensure_ascii=False)}, {json.dumps(lead_sentence, ensure_ascii=False)})',
        ]
        if len(prose_sentences) > 1:
            list_refs: list[str] = []
            for s_idx, sent in enumerate(prose_sentences[:3], start=1):
                item_id = f"pt_{s_idx}"
                sec_name = (
                    top_sources[s_idx - 1]["section"][:42]
                    if s_idx - 1 < len(top_sources)
                    else f"Key Rule {s_idx}"
                )
                list_refs.append(item_id)
                extra_lines.append(
                    f"{item_id} = ListItem({json.dumps(sec_name, ensure_ascii=False)}, {json.dumps(sent, ensure_ascii=False)})"
                )
            root_children.append("key_points")
            extra_lines.append(f"key_points = ListBlock([{', '.join(list_refs)}])")

        if any(w in q_lower for w in ("compare", "versus", "vs", "difference", "तुलना", "পার্থক্য")):
            col_docs = [s["doc_name"] for s in top_sources]
            col_pages = [f"p. {s['page']}" for s in top_sources]
            col_specs = [s["content"].splitlines()[0][:140] for s in top_sources]
            root_children.append("details_tabs")
            extra_lines.extend([
                'details_tabs = Tabs([tab_cmp, tab_notes])',
                'tab_cmp = TabItem("comparison", "Comparison", [cmp_tbl])',
                (
                    "cmp_tbl = Table(["
                    f"Col(\"Document\", {json.dumps(col_docs, ensure_ascii=False)}), "
                    f"Col(\"Page\", {json.dumps(col_pages, ensure_ascii=False)}), "
                    f"Col(\"Specification\", {json.dumps(col_specs, ensure_ascii=False)})"
                    "])"
                ),
                (
                    f'tab_notes = TabItem("findings", "Key Differences", '
                    f'[MarkDownRenderer({json.dumps(prose_text, ensure_ascii=False)})])'
                ),
            ])
        elif any(w in q_lower for w in ("steps", "checklist", "procedure", "how", "कैसे", "প্রক্রিয়া", "কীভাবে")):
            step_refs: list[str] = []
            for idx, s in enumerate(top_sources, start=1):
                step_id = f"step_{idx}"
                step_refs.append(step_id)
                step_title = s["section"][:60]
                step_detail = f"{s['content'].splitlines()[0][:120]} [{s['doc_name']}, p. {s['page']}]"
                extra_lines.append(
                    f"{step_id} = StepsItem({json.dumps(step_title, ensure_ascii=False)}, "
                    f"{json.dumps(step_detail, ensure_ascii=False)})"
                )
            root_children.append("proc_steps")
            extra_lines.append(f"proc_steps = Steps([{', '.join(step_refs)}])")
        else:
            metrics = []
            for s in top_sources:
                for m in _METRIC_RE.findall(s["content"])[:2]:
                    metrics.append(
                        (s["section"][:32], m, f"p. {s['page']}")
                    )
            if len(metrics) >= 2:
                kpi_refs: list[str] = []
                for idx, (m_label, m_val, m_sub) in enumerate(metrics[:3], start=1):
                    kid = f"kpi_{idx}"
                    kpi_refs.append(kid)
                    extra_lines.append(
                        f"{kid} = SnippetCardItem(\"m{idx}\", "
                        f"IconText(Icon(\"gauge\", \"arrows\"), \"neutral\", \"m\", {json.dumps(m_label, ensure_ascii=False)}, {json.dumps(m_sub, ensure_ascii=False)}, false, \"horizontal\"), "
                        f"BoldText(\"number\", {json.dumps(m_val, ensure_ascii=False)}))"
                    )
                if len(kpi_refs) >= 2:
                    root_children.append("kpis")
                    extra_lines.append(f"kpis = SnippetCardBlock([{', '.join(kpi_refs)}])")

        primary_doc = top_sources[0]
        primary_doc_name = primary_doc["doc_name"]
        fu_text = f"Summarize more details from {primary_doc_name}"
        root_children.extend(["inspect_btn", "followups"])
        extra_lines.append(
            f"inspect_btn = Button(\"Inspect Source p. {primary_doc['page']}\", "
            f"@OpenSource({json.dumps(primary_doc_name, ensure_ascii=False)}, {primary_doc['page']}), "
            "\"secondary\")"
        )
        extra_lines.append("followups = FollowUpBlock([fu1])")
        extra_lines.append(
            f"fu1 = FollowUpItem({json.dumps(fu_text, ensure_ascii=False)})"
        )

        root_line = f"root = Stack([{', '.join(root_children)}])"
        return "\n".join([root_line, *extra_lines])

    async def stream_openui(
        self,
        system_prefix: str,
        user_prompt: str,
        max_output_tokens: int = 4096,
        token_budget: int = 32000,
    ) -> AsyncIterator[LLMDelta]:
        est_in = self.enforce_budget(
            system_prefix, user_prompt, max_output_tokens, token_budget
        )
        query, lang = self._extract_query_and_lang(user_prompt)
        clarify_style = self._extract_clarification_style(user_prompt)
        sources = self._parse_sources(user_prompt)
        output = self._synthesize_openui(query, lang, sources, clarify_style=clarify_style)

        chunk_size = 24
        for idx in range(0, len(output), chunk_size):
            yield LLMDelta(text=output[idx : idx + chunk_size])
            await asyncio.sleep(0)

        yield LLMDelta(
            tokens_in=est_in,
            tokens_out=max(1, len(output) // 4),
            done=True,
        )


def build_llm_provider(settings: Settings) -> BaseLLMProvider:
    """Instantiate active BaseLLMProvider using resolve_llm_provider rules."""
    resolved = resolve_llm_provider(settings)
    if resolved == "bedrock":
        return BedrockProvider(
            model_id=settings.bedrock_model_id,
            region_name=settings.aws_region,
            fast_model_id=settings.bedrock_fast_model_id,
        )
    if resolved == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model_id=settings.gemini_model,
            judge_model_id=settings.gemini_judge_model,
        )
    return MockProvider()


_ENTERPRISE_COMPLIANCE_RE = re.compile(
    r"\b(?:nist|sc-\d+|ac-\d+|ia-\d+|au-\d+|aws|well-architected|sec\d+|rel\d+|ops\d+|"
    r"gdpr|dsar|soc\s*2|hipaa|iso\s*27001|privatelink|vpc|kms|fido2|sso|jit|rpo|rto)\b",
    re.IGNORECASE,
)


def build_llm_provider_registry(
    settings: Settings, default_provider: BaseLLMProvider | None = None
) -> dict[str, BaseLLMProvider]:
    """Instantiate all configured LLM providers for automatic routing and explicit user selection."""
    from app.core.config import has_aws_credentials

    registry: dict[str, BaseLLMProvider] = {}
    if default_provider is not None:
        registry[default_provider.provider_name] = default_provider

    if "bedrock" not in registry and has_aws_credentials():
        registry["bedrock"] = BedrockProvider(
            model_id=settings.bedrock_model_id,
            region_name=settings.aws_region,
            fast_model_id=settings.bedrock_fast_model_id,
        )

    if "gemini" not in registry and settings.gemini_api_key.strip():
        registry["gemini"] = GeminiProvider(
            api_key=settings.gemini_api_key,
            model_id=settings.gemini_model,
            judge_model_id=settings.gemini_judge_model,
        )

    return registry


def select_llm_provider(
    *,
    model_preference: str | None,
    default_provider: BaseLLMProvider,
    providers: dict[str, BaseLLMProvider] | None,
    query: str,
    lang: str,
    context_chars: int = 0,
) -> tuple[BaseLLMProvider, str]:
    """Select Amazon Nova 2 Lite (bedrock) or Gemini 3.5 Flash-Lite (gemini) explicitly or automatically.

    Auto-routing policy when both Bedrock and Gemini are available:
    - Hindi / Bengali queries (`hi`/`bn`) -> Gemini 3.5 Flash-Lite (stronger Indic synthesis & tables).
    - Comparative/multi-entity queries (`compare`/`vs`/`difference`/`table`) -> Gemini 3.5 Flash-Lite.
    - Security/compliance/architecture codes or dense multi-chunk context -> Amazon Nova 2 Lite (VPC & cost-optimal).
    - General English fallback -> Amazon Nova 2 Lite.
    """
    from app.core.cache import extract_comparative_markers

    reg = dict(providers or {})
    reg.setdefault(default_provider.provider_name, default_provider)

    pref = (model_preference or "auto").strip().lower()
    if pref in ("bedrock", "gemini", "mock"):
        chosen = reg.get(pref)
        if chosen is None:
            raise ValueError(
                f"Requested model provider '{pref}' is unavailable; check server credentials."
            )
        return chosen, f"manual_{pref}"

    if pref != "auto":
        raise ValueError(f"Unsupported model_preference '{model_preference}'. Expected auto, bedrock, or gemini.")

    has_bedrock = "bedrock" in reg
    has_gemini = "gemini" in reg

    if has_bedrock:
        # Keep Auto mode consistently on Amazon Nova 2 Lite (Bedrock) to avoid slow cross-provider hops;
        # Gemini 3.5 Flash-Lite remains available for explicit user selection and automatic failover.
        if _ENTERPRISE_COMPLIANCE_RE.search(query) or context_chars >= 3500:
            return reg["bedrock"], "auto_enterprise_bedrock"
        return reg["bedrock"], "auto_default_bedrock"

    return default_provider, f"auto_only_{default_provider.provider_name}"
