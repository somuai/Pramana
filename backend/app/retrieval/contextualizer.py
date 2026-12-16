"""History-aware follow-up query rewriter (never leaks prior assistant claims as evidence)."""

from __future__ import annotations

import asyncio
import re
import unicodedata

import structlog

from app.core.sessions import HistoryTurn
from app.generation.greeting import is_pure_greeting
from app.generation.llm_gateway import BaseLLMProvider

logger = structlog.get_logger(__name__)

_FOLLOWUP_PATTERNS = re.compile(
    r"(\b(it|its|that|this|those|these|they|them|their|both|neither|same|above|previous|former|latter)\b"
    r"|^\s*(what about|how about|and what|and how|compare|elaborate|explain more|tell me more|why|how)\b"
    r"|(इसके|उसकी|उसका|उनका|दोनों|और क्या|तुलना|इसके बारे)"
    r"|(এটি|সেটি|তাদের|উভয়|আরও|তুলনা))",
    re.IGNORECASE | re.UNICODE,
)

_CODE_TOKEN_RE = re.compile(
    r"\b[A-Za-z]{1,10}\d*[-\u2010\u2013][A-Za-z0-9]{1,10}(?:\(\d+\))?(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9_])"
    r"|\b[A-Za-z]{2,8}-\d+(?:\(\d+\))?(?![A-Za-z0-9_])"
)
_CMP_INTENT_RE = re.compile(
    r"(\b(?:compare|comparison|versus|vs\.?|difference|both|contrast)\b|तुलना|दोनों|পার্থক্য|উভয়)",
    re.IGNORECASE | re.UNICODE,
)

# Extract anchor terms (e.g. policy codes, capitalized subjects, or core nouns) from prior USER prompts only
_ANCHOR_NOISE = {
    "what", "where", "when", "which", "whom", "whose", "why", "how",
    "are", "the", "and", "for", "with", "from", "about", "does", "into",
    "tell", "compare", "explain", "give", "list", "between", "both",
    "these", "those", "this", "that", "there", "have", "has", "been",
}

_REWRITE_SYSTEM_PREFIX = (
    "You are a search query condenser for an enterprise RAG retriever. "
    "Rewrite the user's latest follow-up question into ONE standalone, self-contained search question "
    "using ONLY entities and topics from prior USER questions in the conversation. "
    "CRITICAL: If the latest follow-up introduces a NEW control, policy, or tier identifier "
    "(for example SC-7(5) or Tier-1) that differs from the prior turn's identifier (for example SC-7(4) or Tier-0), "
    "carry forward ONLY the neutral framework/document family (such as 'NIST control' or 'service tier') "
    "and NEVER copy the prior identifier's specific subtitle or topic words onto the new identifier. "
    "Do NOT answer the question. Output ONLY the rewritten question on a single line."
)


def needs_contextual_rewrite(query: str, history_turns: list[HistoryTurn]) -> bool:
    """Return True if history exists and the query looks context-dependent."""
    if not history_turns:
        return False
    clean = unicodedata.normalize("NFC", query).strip()
    if not clean or is_pure_greeting(clean):
        return False
    if _FOLLOWUP_PATTERNS.search(clean):
        return True
    # Very brief non-greeting follow-up without its own subject
    words = clean.split()
    return len(words) <= 4 and "?" in clean


def _extract_framework_prefix(prior_question: str) -> str:
    """Extract generic framework noun phrase (e.g. 'NIST control', 'AWS security') without control subtitles."""
    cleaned = _CODE_TOKEN_RE.sub(" ", prior_question)
    tokens = re.findall(r"[A-Za-z\u0900-\u097F\u0980-\u09FF]+", cleaned)
    stop = _ANCHOR_NOISE | {"require", "requires", "required", "say", "says", "define", "defines", "mean", "means"}
    kept: list[str] = []
    for tok in tokens:
        if tok.lower() in stop:
            continue
        kept.append(tok)
        if tok.lower() in {"control", "policy", "standard", "tier", "section", "guideline", "rule", "requirement"}:
            break
        if len(kept) >= 2:
            break
    return " ".join(kept) if kept else "control"


def _norm_turn_text(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text).strip()).lower()


def _strict_prior_user_prompts(raw_query: str, history_turns: list[HistoryTurn]) -> list[str]:
    """Return chronologically ordered prior user prompts, strictly excluding the current query."""
    norm_cur = _norm_turn_text(raw_query)
    prompts = [t.content.strip() for t in history_turns if t.role == "user" and t.content.strip()]
    # Strip trailing repeats of the incoming turn (in case DB already persisted it or user retried)
    while prompts and _norm_turn_text(prompts[-1]) == norm_cur:
        prompts.pop()
    return [p for p in prompts if _norm_turn_text(p) != norm_cur]


def _deterministic_rewrite(raw_query: str, history_turns: list[HistoryTurn]) -> str:
    """Combine prior user-question topic with the follow-up cleanly without leaking prior subtitles."""
    user_prompts = _strict_prior_user_prompts(raw_query, history_turns)
    if not user_prompts:
        return raw_query

    latest_user_topic = user_prompts[-1].rstrip("?.।! ")
    followup = raw_query.strip()

    # Search recent prior user turns backwards for control/policy codes if immediate turn lacked one
    prior_codes: list[str] = []
    anchor_for_framework = latest_user_topic
    for cand in reversed(user_prompts[-4:]):
        found = list(dict.fromkeys(_CODE_TOKEN_RE.findall(cand)))
        if found:
            prior_codes = found
            anchor_for_framework = cand
            break

    new_codes = list(dict.fromkeys(_CODE_TOKEN_RE.findall(followup)))
    prior_lower = {c.lower() for c in prior_codes}
    distinct_new = [c for c in new_codes if c.lower() not in prior_lower]

    if prior_codes and distinct_new:
        framework = _extract_framework_prefix(anchor_for_framework)
        new_str = " and ".join(distinct_new)
        if _CMP_INTENT_RE.search(followup):
            prior_str = " and ".join(prior_codes)
            return (
                f"What does {framework} {new_str} require, "
                f"and how does it compare to {framework} {prior_str}?"
            )
        return f"What does {framework} {new_str} require?"

    # Keep anchor context compact so embeddings & lexical FTS stay crisp
    if len(latest_user_topic) > 120:
        tokens = [
            tok for tok in re.findall(r"[A-Za-z0-9_()\-\u0900-\u097F\u0980-\u09FF]+", latest_user_topic)
            if tok.lower() not in _ANCHOR_NOISE and len(tok) > 1
        ]
        latest_user_topic = " ".join(tokens[:14])

    return f"{latest_user_topic} — {followup}"


async def contextualize_query(
    raw_query: str,
    history_turns: list[HistoryTurn],
    llm_provider: BaseLLMProvider | None = None,
) -> tuple[str, bool]:
    """Rewrite a follow-up query using up to the last 4 turns of user context.

    Strictly avoids feeding prior assistant answers as factual evidence so any prior ambiguity
    never compounds; hybrid retrieval runs fresh against the rewritten standalone query.
    """
    nfc_raw = unicodedata.normalize("NFC", raw_query).strip()
    recent_user_turns = _strict_prior_user_prompts(nfc_raw, history_turns)[-4:]
    if not recent_user_turns or not needs_contextual_rewrite(nfc_raw, history_turns):
        return nfc_raw, False

    # Fast zero-latency deterministic resolution when explicit control/policy codes switch
    det_rewritten = _deterministic_rewrite(nfc_raw, history_turns)
    if _CODE_TOKEN_RE.search(det_rewritten) and det_rewritten != nfc_raw:
        return unicodedata.normalize("NFC", det_rewritten), True

    # Use live LLM condensation when non-mock provider is active, with fast timeout & deterministic fallback
    if llm_provider is not None and llm_provider.provider_name != "mock":
        history_block = "\n".join(
            f"Prior User Question {idx + 1}: {q}" for idx, q in enumerate(recent_user_turns)
        )
        prompt = (
            f"{history_block}\n"
            f"Latest Follow-up Question: {nfc_raw}\n\n"
            "Standalone Search Question:"
        )
        try:
            chunks: list[str] = []

            async def _collect() -> str:
                async for delta in llm_provider.stream_openui(
                    system_prefix=_REWRITE_SYSTEM_PREFIX,
                    user_prompt=prompt,
                    max_output_tokens=120,
                    token_budget=4000,
                ):
                    if delta.text:
                        chunks.append(delta.text)
                return "".join(chunks).strip()

            rewritten = await asyncio.wait_for(_collect(), timeout=3.5)
            # Clean any accidental quotes/prefixes returned by model
            rewritten = rewritten.splitlines()[0].strip().strip('"').strip("'")
            if (
                rewritten
                and len(rewritten) >= 6
                and "AnswerProse" not in rewritten
                and "root =" not in rewritten
            ):
                logger.info(
                    "query_contextualized_llm",
                    raw_query=nfc_raw,
                    rewritten_query=rewritten,
                )
                return unicodedata.normalize("NFC", rewritten), True
        except Exception as exc:
            logger.debug("query_contextualize_llm_fallback", error=str(exc))

    rewritten_det = _deterministic_rewrite(nfc_raw, history_turns)
    logger.info(
        "query_contextualized_deterministic",
        raw_query=nfc_raw,
        rewritten_query=rewritten_det,
    )
    return unicodedata.normalize("NFC", rewritten_det), True
