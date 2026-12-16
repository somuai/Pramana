"""Milestone 2 functional tests: Bedrock/Gemini streaming, OpenUI filter, Stage 1/2 gates."""

from __future__ import annotations

import asyncio
import sys
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.generation.abstention import build_abstention_openui, should_abstain_pre_llm
from app.generation.llm_gateway import BedrockProvider, GeminiProvider, LLMDelta
from app.generation.openui_stream import CitationVerifier, OpenUIStreamProcessor
from app.retrieval.hybrid import RetrievedChunk


def _sample_chunks() -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            chunk_id="c1",
            document_id="d1",
            doc_name="01_infosec_access_control_policy.pdf",
            page_number=1,
            section_title="1. Identity, Authentication & MFA Standards",
            chunk_index=0,
            content="Hardware-backed FIDO2 security keys are mandatory for privileged roles. Admin sessions expire after 2 hours.",
            contextual_content="Document: 01_infosec_access_control_policy.pdf | Page: 1 | Section: 1. Identity\nHardware-backed FIDO2...",
            dense_rank=1,
            lexical_rank=1,
            rrf_score=0.032,
            rerank_score=0.88,
        ),
        RetrievedChunk(
            chunk_id="c2",
            document_id="d2",
            doc_name="11_karmachari_avkash_vyay_niti.pdf",
            page_number=1,
            section_title="1. वार्षिक अवकाश नियम",
            chunk_index=0,
            content="सभी पूर्णकालिक कर्मचारियों को प्रति वर्ष 18 सवैतनिक अर्जित अवकाश मिलते हैं।",
            contextual_content="Document: 11_karmachari_avkash_vyay_niti.pdf | Page: 1\nसभी पूर्णकालिक...",
            dense_rank=2,
            lexical_rank=2,
            rrf_score=0.031,
            rerank_score=0.79,
        ),
    ]


@pytest.mark.asyncio
async def test_bedrock_provider_mocked_converse_stream(monkeypatch) -> None:
    captured: dict = {}

    class FakeBedrockClient:
        def converse_stream(self, **kwargs):
            captured.update(kwargs)
            return {
                "stream": [
                    {
                        "contentBlockDelta": {
                            "delta": {"text": 'root = Stack([body])\nbody = MarkDownRenderer("FIDO2 is required.'}
                        }
                    },
                    {"contentBlockDelta": {"delta": {"text": '")'}}},
                    {"metadata": {"usage": {"inputTokens": 120, "outputTokens": 24}}},
                ]
            }

    fake_session = MagicMock()
    fake_session.client.return_value = FakeBedrockClient()
    monkeypatch.setattr("app.generation.llm_gateway.boto3.Session", lambda **_: fake_session)

    provider = BedrockProvider()
    assert provider.model_id == "us.amazon.nova-2-lite-v1:0"

    deltas = []
    async for d in provider.stream_openui("STATIC_SYS", "USER_Q", max_output_tokens=1024):
        deltas.append(d)

    assert captured["modelId"] == "us.amazon.nova-2-lite-v1:0"
    assert captured["system"] == [{"text": "STATIC_SYS"}]
    assert captured["inferenceConfig"] == {"maxTokens": 1024}
    assert "".join(d.text for d in deltas if d.text) == 'root = Stack([body])\nbody = MarkDownRenderer("FIDO2 is required.")'
    done_event = [d for d in deltas if d.done][-1]
    assert done_event.tokens_in == 120
    assert done_event.tokens_out == 24


@pytest.mark.asyncio
async def test_gemini_provider_mocked_interactions_step_delta(monkeypatch) -> None:
    captured: dict = {}

    class FakeAsyncInteractions:
        async def create(self, **kwargs):
            captured.update(kwargs)

            async def _gen():
                yield SimpleNamespace(
                    event_type="interaction.created",
                    interaction=SimpleNamespace(id="int_1"),
                )
                yield SimpleNamespace(
                    event_type="step.delta",
                    delta=SimpleNamespace(type="text", text='root = Stack([body])\nbody = MarkDownRenderer('),
                )
                yield SimpleNamespace(
                    event_type="step.delta",
                    delta=SimpleNamespace(type="thought_summary", text="ignored thought"),
                )
                yield SimpleNamespace(
                    event_type="step.delta",
                    delta=SimpleNamespace(type="text", text='"FIDO2 is mandatory.")'),
                )
                yield SimpleNamespace(
                    event_type="interaction.completed",
                    interaction=SimpleNamespace(
                        usage=SimpleNamespace(total_input_tokens=200, total_output_tokens=30)
                    ),
                )

            return _gen()

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key
            self.aio = SimpleNamespace(interactions=FakeAsyncInteractions())

    fake_genai_mod = types.ModuleType("google.genai")
    fake_genai_mod.Client = FakeClient  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google.genai", fake_genai_mod)
    google_pkg = sys.modules.get("google") or types.ModuleType("google")
    google_pkg.genai = fake_genai_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google", google_pkg)

    provider = GeminiProvider(api_key="test-key", model_id="gemini-3.5-flash-lite")
    deltas = []
    async for d in provider.stream_openui("SYS", "Q", max_output_tokens=2048):
        deltas.append(d)

    # Verify Interactions API compliance & zero deprecated sampling parameters
    assert captured["model"] == "gemini-3.5-flash-lite"
    assert captured["stream"] is True
    assert captured["generation_config"]["thinking_level"] == "minimal"
    for forbidden in ("temperature", "top_p", "top_k"):
        assert forbidden not in captured["generation_config"]
        assert forbidden not in captured

    text = "".join(d.text for d in deltas if d.text)
    assert text == 'root = Stack([body])\nbody = MarkDownRenderer("FIDO2 is mandatory.")'
    done_event = [d for d in deltas if d.done][-1]
    assert done_event.tokens_in == 200
    assert done_event.tokens_out == 30


@pytest.mark.asyncio
async def test_citation_verifier_strips_hallucinated_citations_and_splits_tts() -> None:
    chunks = _sample_chunks()
    emitted_deltas: list[str] = []
    tts_queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def _on_delta(d: str) -> None:
        emitted_deltas.append(d)

    async def _fake_stream():
        text = (
            'root = Stack([hdr, body, chart, fu])\n'
            'hdr = CardHeader("Policy", null)\n'
            'body = MarkDownRenderer('
            '"FIDO2 is mandatory [01_infosec_access_control_policy.pdf, p. 1]. '
            'Uptime is 99.9% [fabricated_doc.pdf, p. 99]. '
            'कर्मचारियों को 18 अवकाश मिलते हैं [11_karmachari_avkash_vyay_niti.pdf, p. 1]।")\n'
            'chart = BarChart(["Admin TTL"], [Series("Hours", [2])])\n'
            'fu = FollowUpBlock([FollowUpItem("Check session policy")])'
        )
        for i in range(0, len(text), 7):
            yield LLMDelta(text=text[i : i + 7])
        yield LLMDelta(tokens_in=50, tokens_out=40, done=True)

    processor = OpenUIStreamProcessor(
        chunks=chunks,
        target_lang="en",
        on_ui_delta=_on_delta,
        tts_queue=tts_queue,
    )
    res = await processor.consume(_fake_stream())

    combined = "".join(emitted_deltas)
    assert combined == res.openui_text
    assert "[01_infosec_access_control_policy.pdf, p. 1]" in combined
    assert "[11_karmachari_avkash_vyay_niti.pdf, p. 1]" in combined
    assert "[fabricated_doc.pdf, p. 99]" not in combined
    assert "[fabricated_doc.pdf, p. 99]" in res.stripped_citations
    assert len(res.verified_citations) == 2

    queued_clauses: list[str] = []
    while True:
        item = await tts_queue.get()
        if item is None:
            break
        queued_clauses.append(item)

    assert len(queued_clauses) == 4
    assert "99.9%" in queued_clauses[2]
    assert "fabricated_doc" not in " ".join(queued_clauses)
    assert "[01_infosec" not in " ".join(queued_clauses)
    assert "Check session policy" not in " ".join(queued_clauses)


@pytest.mark.asyncio
async def test_stage1_and_stage2_abstention_emit_clean_standalone_callout() -> None:
    chunks = _sample_chunks()
    assert should_abstain_pre_llm(chunks, threshold=0.95) is True
    assert should_abstain_pre_llm(chunks, threshold=0.25) is False
    assert should_abstain_pre_llm([], threshold=0.25) is True

    openui_abstain, tts_abstain = build_abstention_openui("hi", ["11_karmachari_avkash_vyay_niti.pdf"])
    assert openui_abstain.startswith("root = Stack([callout])")
    assert "AbstentionCallout(" in openui_abstain
    assert "प्रमाण" in tts_abstain

    async def _insufficient_stream():
        yield LLMDelta(text="INSUFFICIENT_EVIDENCE")
        yield LLMDelta(tokens_in=40, tokens_out=4, done=True)

    tts_queue: asyncio.Queue[str | None] = asyncio.Queue()
    processor = OpenUIStreamProcessor(chunks=chunks, target_lang="bn", tts_queue=tts_queue)
    res = await processor.consume(_insufficient_stream())
    assert res.abstained is True
    assert res.openui_text.startswith("root = Stack([callout])")
    assert "AbstentionCallout(" in res.openui_text


def test_auto_llm_router_and_manual_model_selection() -> None:
    from app.generation.llm_gateway import BedrockProvider, GeminiProvider, select_llm_provider

    bedrock = BedrockProvider(model_id="us.amazon.nova-2-lite-v1:0", region_name="us-east-1")
    gemini = GeminiProvider(api_key="test-key", model_id="gemini-3.5-flash-lite")
    providers = {"bedrock": bedrock, "gemini": gemini}

    # Auto mode stays consistently on Amazon Nova 2 Lite to avoid slow cross-provider hops
    p_hi, r_hi = select_llm_provider(
        model_preference="auto",
        default_provider=bedrock,
        providers=providers,
        query="कर्मचारियों को कितने अर्जित अवकाश मिलते हैं?",
        lang="hi",
    )
    assert p_hi.provider_name == "bedrock"
    assert r_hi == "auto_default_bedrock"

    p_cmp, r_cmp = select_llm_provider(
        model_preference="auto",
        default_provider=bedrock,
        providers=providers,
        query="Compare SC-7(4) vs SC-7(5) requirements",
        lang="en",
    )
    assert p_cmp.provider_name == "bedrock"
    assert r_cmp == "auto_enterprise_bedrock"

    # Auto mode routes English enterprise compliance & long context to Amazon Nova 2 Lite
    p_ent, r_ent = select_llm_provider(
        model_preference="auto",
        default_provider=bedrock,
        providers=providers,
        query="What does NIST SC-7(4) require for perimeter protection?",
        lang="en",
        context_chars=1200,
    )
    assert p_ent.provider_name == "bedrock"
    assert r_ent == "auto_enterprise_bedrock"

    # Manual user overrides strictly select requested model
    p_man_gem, r_man_gem = select_llm_provider(
        model_preference="gemini",
        default_provider=bedrock,
        providers=providers,
        query="What does NIST SC-7(4) require?",
        lang="en",
    )
    assert p_man_gem.provider_name == "gemini"
    assert r_man_gem == "manual_gemini"

    p_man_bed, r_man_bed = select_llm_provider(
        model_preference="bedrock",
        default_provider=bedrock,
        providers=providers,
        query="कर्मचारियों को कितने अवकाश मिलते हैं?",
        lang="hi",
    )
    assert p_man_bed.provider_name == "bedrock"
    assert r_man_bed == "manual_bedrock"

    with pytest.raises(ValueError, match="unavailable"):
        select_llm_provider(
            model_preference="gemini",
            default_provider=bedrock,
            providers={"bedrock": bedrock},
            query="hello",
            lang="en",
        )
