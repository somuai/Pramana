"""Functional tests for Voice STT/TTS: sanitization, lazy Whisper load, voices, endpoints, barge-in."""

from __future__ import annotations

import asyncio
import base64
import inspect
import os
import sys
import types
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import Settings


def test_sanitize_for_speech_strips_openui_dsl_citations_and_markdown() -> None:
    from app.voice.tts import sanitize_for_speech

    dsl_payload = (
        'root = Stack([hdr, body, caps, tbl, fu, callout])\n'
        'hdr = CardHeader("Privileged Access Controls", null)\n'
        'body = MarkDownRenderer('
        '"Hardware FIDO2 keys are **mandatory** [01_infosec_access_control_policy.pdf, p. 1] '
        'and `admin` sessions expire after 2 hours [01_infosec_access_control_policy.pdf, p. 2]. '
        'सभी कर्मचारियों को 18 अवकाश मिलते हैं [11_karmachari_avkash_vyay_niti.pdf, p. 1]। '
        'প্রিভিলেজড সেশনের মেয়াদ ২ ঘণ্টা [13_tathya_suraksha_niti.pdf, p. 1]।")\n'
        'caps = SnippetCardBlock([SnippetCardItem("ttl", IconText(Icon("clock", "time"), "neutral", "m", "Admin TTL", null, false, "horizontal"), BoldText("number", "2 hours"))])\n'
        'tbl = Table([Col("Tier", ["Starter"]), Col("Limit", ["120 req/min"])])\n'
        'fu = FollowUpBlock([FollowUpItem("Ask another question")])\n'
        'callout = AbstentionCallout("Insufficient", "No evidence found.", ["01_infosec_access_control_policy.pdf"])'
    )

    clean = sanitize_for_speech(dsl_payload)
    assert clean
    for forbidden in (
        "root =",
        "Stack",
        "CardHeader",
        "MarkDownRenderer",
        "SnippetCardBlock",
        "FollowUpBlock",
        "AbstentionCallout",
        "01_infosec_access_control_policy.pdf",
        "11_karmachari_avkash_vyay_niti.pdf",
        "13_tathya_suraksha_niti.pdf",
        "p. 1",
        "p. 2",
        "**",
        "`",
    ):
        assert forbidden not in clean

    assert "Hardware FIDO2 keys are mandatory" in clean
    assert "admin sessions expire after 2 hours" in clean
    assert "सभी कर्मचारियों को 18 अवकाश मिलते हैं" in clean
    assert "প্রিভিলেজড সেশনের মেয়াদ ২ ঘণ্টা" in clean


@pytest.mark.asyncio
async def test_preload_stt_false_lazy_loads_whisper_on_first_call(monkeypatch) -> None:
    from app.voice import stt as stt_mod
    from app.voice.stt import STTService

    cfg = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
    )
    assert cfg.preload_stt is False

    load_calls: list[dict] = []

    class FakeWhisperModel:
        def __init__(self, model_size_or_path: str, **kwargs) -> None:
            load_calls.append({"model": model_size_or_path, **kwargs})

        def transcribe(self, audio_path: str, **kwargs):
            seg = SimpleNamespace(text="Hardware FIDO2 keys are required.")
            info = SimpleNamespace(language="en", duration=1.2)
            return [seg], info

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    if hasattr(stt_mod, "WhisperModel"):
        monkeypatch.setattr(stt_mod, "WhisperModel", FakeWhisperModel)

    service = STTService(preload=False)
    assert len(load_calls) == 0, "WhisperModel must NOT load when PRELOAD_STT=false"

    result = await service.transcribe_bytes(
        b"RIFF\x24\x00\x00\x00WAVEfmt ",
        filename="probe.wav",
        lang_hint="en",
    )
    assert len(load_calls) == 1
    assert load_calls[0]["device"] == "cpu"
    assert load_calls[0]["compute_type"] == "int8"
    assert "FIDO2" in result.text
    assert result.detected_lang == "en"
    assert result.duration_ms >= 0.0


@pytest.mark.asyncio
async def test_edge_tts_voice_selection_for_en_hi_bn(monkeypatch) -> None:
    from app.voice import tts as tts_mod
    from app.voice.tts import TTSService

    recorded_calls: list[tuple[str, str]] = []

    class FakeCommunicate:
        def __init__(self, text: str, voice: str) -> None:
            recorded_calls.append((text, voice))

        async def stream(self):
            yield {"type": "audio", "data": b"ID3-fake-mp3-frame"}

    fake_edge = types.ModuleType("edge_tts")
    fake_edge.Communicate = FakeCommunicate  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "edge_tts", fake_edge)
    if hasattr(tts_mod, "edge_tts"):
        monkeypatch.setattr(tts_mod, "edge_tts", fake_edge)

    sig = inspect.signature(TTSService.__init__)
    kwargs = {"provider": "edge"} if "provider" in sig.parameters else {"tts_provider": "edge"}
    service = TTSService(**kwargs)

    expected = {
        "en": ("en-IN-NeerjaNeural", "Session expires in two hours."),
        "hi": ("hi-IN-SwaraNeural", "अवकाश नियम लागू हैं।"),
        "bn": ("bn-IN-TanishaaNeural", "নিরাপত্তা নীতি প্রযোজ্য।"),
    }
    for lang, (expected_voice, sample_text) in expected.items():
        if hasattr(service, "synthesize"):
            out = await service.synthesize(sample_text, lang)
            if isinstance(out, tuple):
                audio_bytes = out[0]
            elif hasattr(out, "audio_bytes"):
                audio_bytes = out.audio_bytes
            else:
                audio_bytes = out
            assert audio_bytes
        else:
            q: asyncio.Queue[str | None] = asyncio.Queue()
            await q.put(sample_text)
            await q.put(None)

            async def _noop(seq: int, mime: str, data: bytes, clause: str) -> None:
                return None

            await service.stream_tts_queue(q, lang, _noop)

    assert [voice for _, voice in recorded_calls] == [
        "en-IN-NeerjaNeural",
        "hi-IN-SwaraNeural",
        "bn-IN-TanishaaNeural",
    ]


@pytest.mark.asyncio
async def test_voice_tts_live_endpoint_and_mocked_stt_route() -> None:
    from app.api.voice import router as voice_router
    from app.voice.stt import STTResult

    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    async with httpx.AsyncClient(base_url=base_url, timeout=20.0) as client:
        for lang, expected_voice, raw_text in (
            (
                "en",
                "en-IN-NeerjaNeural",
                'root = Stack([body])\nbody = MarkDownRenderer("FIDO2 keys are mandatory [01_infosec_access_control_policy.pdf, p. 1].")',
            ),
            ("hi", "hi-IN-SwaraNeural", "सभी कर्मचारियों को 18 अवकाश मिलते हैं [11_karmachari_avkash_vyay_niti.pdf, p. 1]।"),
            ("bn", "bn-IN-TanishaaNeural", "প্রিভিলেজড সেশনের মেয়াদ ২ ঘণ্টা [13_tathya_suraksha_niti.pdf, p. 1]।"),
        ):
            resp = await client.post("/api/voice/tts", json={"text": raw_text, "lang": lang})
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["voice"] == expected_voice
            assert "MarkDownRenderer" not in data["clean_text"]
            assert "p. 1" not in data["clean_text"]
            assert len(base64.b64decode(data["audio_b64"])) > 0
            assert data["mime_type"]

    # Verify /api/voice/stt and /api/voice/transcribe router contract with mocked STTService
    class FakeSTTService:
        async def transcribe_bytes(
            self, audio_bytes: bytes, filename: str = "audio.webm", lang_hint: str | None = None
        ) -> STTResult:
            assert len(audio_bytes) > 0
            return STTResult(
                text="What is the admin session timeout?",
                detected_lang=lang_hint or "en",
                duration_ms=42.5,
            )

    test_app = FastAPI()
    test_app.include_router(voice_router)
    test_app.state.stt_service = FakeSTTService()

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as app_client:
        for route in ("/api/voice/stt", "/api/voice/transcribe"):
            r = await app_client.post(
                route,
                files={"file": ("query.webm", b"\x1a\x45\xdf\xa3mock-audio", "audio/webm")},
                data={"lang": "en"},
            )
            assert r.status_code == 200, r.text
            payload = r.json()
            assert payload["text"] == "What is the admin session timeout?"
            assert payload["detected_lang"] == "en"
            assert payload["duration_ms"] == pytest.approx(42.5)


@pytest.mark.asyncio
async def test_stream_tts_queue_barge_in_cancellation() -> None:
    from app.voice.tts import TTSService

    sig = inspect.signature(TTSService.__init__)
    kwargs = {"provider": "mock"} if "provider" in sig.parameters else {"tts_provider": "mock"}
    service = TTSService(**kwargs)

    tts_queue: asyncio.Queue[str | None] = asyncio.Queue()
    for clause in (
        "First clause about FIDO2 hardware keys.",
        "Second clause about two hour admin sessions.",
        "Third clause that should be cancelled.",
        "Fourth clause that must never play.",
    ):
        await tts_queue.put(clause)
    await tts_queue.put(None)

    cancel_event = asyncio.Event()
    emitted: list[tuple[int, str, bytes, str]] = []

    async def _on_chunk(seq: int, mime_type: str, audio_bytes: bytes, clause_text: str) -> None:
        emitted.append((seq, mime_type, audio_bytes, clause_text))
        if seq == 0:
            cancel_event.set()

    ttfa_ms = await service.stream_tts_queue(
        tts_queue,
        "en",
        _on_chunk,
        cancel_event=cancel_event,
    )
    assert ttfa_ms is not None and ttfa_ms >= 0.0
    assert len(emitted) == 1
    assert emitted[0][0] == 0
    assert len(emitted[0][2]) > 0
    assert "First clause" in emitted[0][3]


@pytest.mark.asyncio
async def test_stt_auto_provider_webm_mime_and_native_scripts() -> None:
    from app.core.config import resolve_stt_provider
    from app.voice.stt import STTService, _guess_audio_suffix_and_mime

    assert _guess_audio_suffix_and_mime("audio.webm") == (".webm", "audio/webm")
    assert _guess_audio_suffix_and_mime("voice.ogg") == (".ogg", "audio/ogg")

    cfg_with_key = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
        STT_PROVIDER="auto",
        GEMINI_API_KEY="test-key",
    )
    assert resolve_stt_provider(cfg_with_key) == "gemini"

    cfg_no_key = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
        STT_PROVIDER="auto",
        GEMINI_API_KEY="",
    )
    assert resolve_stt_provider(cfg_no_key) == "faster_whisper"

    recorded_inputs: list[dict] = []

    class FakeInteractions:
        async def create(self, **kwargs):
            recorded_inputs.append(kwargs)
            return SimpleNamespace(output_text="कर्मचारियों को कितने अवकाश मिलते हैं?")

    svc = STTService(provider="gemini", gemini_api_key="test-key")
    svc._genai_client = SimpleNamespace(aio=SimpleNamespace(interactions=FakeInteractions()))
    res = await svc.transcribe_bytes(b"\x1a\x45\xdf\xa3webm", filename="mic.webm", lang_hint=None)

    assert recorded_inputs[0]["model"] == "gemini-3.5-flash-lite"
    assert recorded_inputs[0]["input"][0]["mime_type"] == "audio/webm"
    assert res.detected_lang == "hi"
    assert "अवकाश" in res.text
