"""Regression tests for conversational clarification follow-ups, Hinglish/Banglish detection, and voice edge cases."""

from __future__ import annotations

import io
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

from app.core.config import Settings
from app.core.sessions import HistoryTurn
from app.generation.greeting import build_clarification_needed_openui
from app.generation.llm_gateway import MockProvider
from app.generation.pipeline import run_rag_pipeline
from app.retrieval.contextualizer import analyze_clarification, contextualize_query
from app.retrieval.hybrid import RetrievalResult, RetrievedChunk
from app.voice.lang import detect_explicit_language_request, detect_query_language
from app.voice.stt import STTService, _is_phantom_or_noise_transcript


def _make_wav_bytes(samples: np.ndarray, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes((np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes())
    return buf.getvalue()


def test_multilingual_hinglish_banglish_and_explicit_target_detection() -> None:
    # Genuine English enterprise queries must NEVER be misclassified
    assert detect_query_language("What does NIST control SC-7(4) require?") == "en"
    assert detect_query_language("What is the Tier-0 RPO and admin session TTL?") == "en"
    assert detect_query_language("Give me an example of MFA fallback policy") == "en"

    # Explicit target language switches win cleanly across scripts
    assert detect_explicit_language_request("Explain SC-7(4) in Hindi") == "hi"
    assert detect_query_language("Explain SC-7(4) in Hindi") == "hi"
    assert detect_query_language("Compare both in Bengali") == "bn"
    assert detect_query_language("इसे अंग्रेज़ी में समझाओ") == "en"
    assert detect_query_language("এটা ইংরেজিতে বলো") == "en"

    # Native scripts
    assert detect_query_language("मुझे समझ नहीं आया, आसान शब्दों में समझाओ") == "hi"
    assert detect_query_language("আমি বুঝতে পারিনি, সহজ করে বলো") == "bn"

    # Romanized Hinglish & Banglish phrases
    assert detect_query_language("mujhe samajh nahi aaya, aasan bhasha mein samjhao") == "hi"
    assert detect_query_language("samjhao") == "hi"
    assert detect_query_language("ami bujhte parini, sohoj kore bujhiye bolo") == "bn"
    assert detect_query_language("banglay bujhao") == "bn"


@pytest.mark.asyncio
async def test_meta_clarification_intent_en_hi_bn_and_multihop() -> None:
    history_t1 = [
        HistoryTurn(role="user", content="What does NIST control SC-7(4) require?"),
        HistoryTurn(role="assistant", content="SC-7(4) enforces external telecommunications protection."),
    ]

    for followup in (
        "I don't understand it, explain it",
        "मुझे समझ नहीं आया, आसान शब्दों में समझाओ",
        "mujhe samajh nahi aaya, Hindi mein samjhao",
        "আমি বুঝতে পারিনি, সহজ করে বলো",
        "ami bujhte parini, bujhiye bolo",
    ):
        intent = analyze_clarification(followup, history_t1)
        assert intent.is_clarification is True, f"Failed for {followup}"
        assert intent.needs_topic_prompt is False
        assert intent.topic_query == "What does NIST control SC-7(4) require?"

        rewritten, changed = await contextualize_query(followup, history_t1)
        assert changed is True
        assert rewritten == "What does NIST control SC-7(4) require?"

    # Nested Turn 1 -> Turn 2 comparison -> Turn 3 confused clarification retains BOTH comparison codes
    nested_history = [
        HistoryTurn(role="user", content="What does NIST control SC-7(4) require?"),
        HistoryTurn(role="assistant", content="SC-7(4) details..."),
        HistoryTurn(role="user", content="What about SC-7(5), and compare both?"),
        HistoryTurn(role="assistant", content="SC-7(5) details..."),
    ]
    nested_intent = analyze_clarification("I don't understand it, give me an example", nested_history)
    assert nested_intent.is_clarification is True
    assert nested_intent.style == "example"
    assert nested_intent.topic_query is not None
    assert "SC-7(4)" in nested_intent.topic_query
    assert "SC-7(5)" in nested_intent.topic_query

    # Out-of-corpus factual probes or new entity questions MUST NOT trigger clarification hijack
    assert analyze_clarification("What is the cafeteria sushi menu?", history_t1).is_clarification is False
    assert analyze_clarification("Give me an example of MFA fallback policy", history_t1).is_clarification is False

    # Zero-history confusion asks politely instead of running empty vector search
    zero_intent = analyze_clarification("I don't understand it, explain it", [])
    assert zero_intent.is_clarification is True
    assert zero_intent.needs_topic_prompt is True
    for lang in ("en", "hi", "bn"):
        openui_text, spoken = build_clarification_needed_openui(lang)
        assert openui_text.startswith("root = Stack(")
        assert spoken


@pytest.mark.asyncio
async def test_pipeline_clarification_bypasses_tier1_collision_and_preserves_grounding() -> None:
    pool = MagicMock()
    cache = MagicMock()
    cache.get_tier1_exact = AsyncMock(return_value=None)
    cache.get_tier2_semantic = AsyncMock(return_value=None)
    cache.set_both = AsyncMock()

    embedder = MagicMock()
    embedder.embed_query = AsyncMock(return_value=[0.05] * 384)
    embedder.embed_query_with_stats = AsyncMock(return_value=([0.05] * 384, 1, 0.2))
    reranker = MagicMock()
    llm = MockProvider()
    settings = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
        PIPELINE_MODE="optimized",
        LLM_PROVIDER="mock",
    )

    sample_chunk = RetrievedChunk(
        chunk_id="c1",
        document_id="d1",
        doc_name="NIST.SP.800-53r5.pdf",
        page_number=284,
        section_title="SC-7(4) External Telecommunications Services",
        chunk_index=10,
        content=(
            "SC-7(4) requires the organization to implement a managed interface for each external "
            "telecommunication service and establish a traffic flow policy for each managed interface."
        ),
        contextual_content=(
            "Document: NIST.SP.800-53r5.pdf | Page: 284 | Section: SC-7(4) External Telecommunications Services\n"
            "SC-7(4) requires the organization to implement a managed interface for each external "
            "telecommunication service and establish a traffic flow policy for each managed interface."
        ),
        dense_rank=1,
        lexical_rank=1,
        rrf_score=0.032,
        rerank_score=0.91,
    )

    history = [
        HistoryTurn(role="user", content="What does SC-7(4) require?"),
        HistoryTurn(role="assistant", content="Previous technical answer."),
    ]

    with (
        patch("app.generation.pipeline.get_corpus_version", new=AsyncMock(return_value=12)),
        patch("app.generation.pipeline.get_recent_history_turns", new=AsyncMock(return_value=history)),
        patch(
            "app.generation.pipeline.hybrid_retrieve",
            new=AsyncMock(
                return_value=RetrievalResult(
                    chunks=[sample_chunk],
                    query_embedding=[0.05] * 384,
                    retrieval_ms=11.0,
                    rerank_ms=14.0,
                    batch_size=1,
                    queue_wait_ms=0.0,
                )
            ),
        ) as mock_retrieve,
        patch("app.generation.pipeline._log_query", new=AsyncMock()),
        patch("app.generation.pipeline.persist_turn_pair", new=AsyncMock()),
    ):
        # Hinglish follow-up over English NIST doc -> must resolve topic to SC-7(4) and respond in Hindi ('hi')
        res_hi = await run_rag_pipeline(
            pool=pool,
            cache=cache,
            embedder=embedder,
            reranker=reranker,
            llm_provider=llm,
            settings=settings,
            query="mujhe samajh nahi aaya, Hindi mein samjhao",
            session_id="00000000-0000-0000-0000-000000000001",
        )
        assert res_hi.telemetry.abstained is False
        assert res_hi.telemetry.detected_lang == "hi"
        assert res_hi.telemetry.rewritten_query == "What does SC-7(4) require?"
        assert cache.get_tier1_exact.await_count == 0
        assert cache.get_tier2_semantic.await_count == 0
        assert cache.set_both.await_count == 0
        assert "सरल शब्दों में:" in res_hi.openui_text
        assert "[NIST.SP.800-53r5.pdf, p. 284]" in res_hi.openui_text
        assert mock_retrieve.call_args.kwargs["query"] == "What does SC-7(4) require?"

        # Banglish follow-up -> detected_lang == 'bn'
        res_bn = await run_rag_pipeline(
            pool=pool,
            cache=cache,
            embedder=embedder,
            reranker=reranker,
            llm_provider=llm,
            settings=settings,
            query="ami bujhte parini, bujhiye bolo",
            session_id="00000000-0000-0000-0000-000000000001",
        )
        assert res_bn.telemetry.detected_lang == "bn"
        assert "সহজ ভাষায়:" in res_bn.openui_text

        # Punctuation-only query raises clear validation ValueError
        with pytest.raises(ValueError, match="clear question"):
            await run_rag_pipeline(
                pool=pool,
                cache=cache,
                embedder=embedder,
                reranker=reranker,
                llm_provider=llm,
                settings=settings,
                query="??? ...",
            )


@pytest.mark.asyncio
async def test_whisper_phantom_silence_filter_and_hinglish_voice_lang() -> None:
    assert _is_phantom_or_noise_transcript("Thank you.", 0.005) is True
    assert _is_phantom_or_noise_transcript("...", 0.05) is True
    assert _is_phantom_or_noise_transcript("Thank you for your guidance on SC-7", 0.05) is False

    # Quiet background noise where Whisper hallucinates phantom "Thank you." must be rejected cleanly
    t = np.linspace(0, 1.0, 16000, dtype=np.float32)
    quiet_hum_wav = _make_wav_bytes(0.01 * np.sin(2 * np.pi * 60.0 * t))

    class FakeWhisperPhantom:
        def transcribe(self, audio, language=None, vad_filter=True, **kwargs):
            return [SimpleNamespace(text="Thank you.")], SimpleNamespace(language="en")

    svc = STTService(provider="faster_whisper")
    svc._model = FakeWhisperPhantom()
    with pytest.raises(ValueError, match="clear speech"):
        await svc.transcribe_bytes(quiet_hum_wav, filename="mic.wav", lang_hint=None)

    # Clear voice tone speaking Hinglish phrase resolves to 'hi' even if Whisper tagged 'en'
    loud_wav = _make_wav_bytes(0.2 * np.sin(2 * np.pi * 440.0 * t))

    class FakeWhisperHinglish:
        def transcribe(self, audio, language=None, vad_filter=True, **kwargs):
            return (
                [SimpleNamespace(text="mujhe samajh nahi aaya, Hindi mein samjhao")],
                SimpleNamespace(language="en"),
            )

    svc._model = FakeWhisperHinglish()
    res = await svc.transcribe_bytes(loud_wav, filename="mic.wav", lang_hint=None)
    assert res.detected_lang == "hi"
