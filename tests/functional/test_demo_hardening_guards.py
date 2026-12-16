"""Functional & live integration tests for pre-demo resilience and enterprise query traps."""

from __future__ import annotations

import io
import os
import wave
from types import SimpleNamespace

import fitz
import httpx
import numpy as np
import pytest

from app.generation.greeting import (
    build_catalog_openui,
    build_empty_corpus_openui,
    is_catalog_inventory_query,
)
from app.ingestion.parser import (
    CorruptDocumentError,
    EncryptedPDFError,
    ScannedPDFNoTextError,
    parse_document,
)
from app.retrieval.hybrid import condense_long_query_for_retrieval
from app.voice.stt import STTService, _collect_segments_text


def _make_blank_pdf() -> bytes:
    doc = fitz.open()
    doc.new_page()  # 0 extractable text -> scanned/image-only simulation
    return doc.tobytes()


def _make_encrypted_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Confidential Enterprise Policy")
    return doc.tobytes(
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner-secret",
        user_pw="user-secret",
    )


def _make_wav_bytes(samples: np.ndarray, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes((np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes())
    return buf.getvalue()


@pytest.mark.asyncio
async def test_parser_rejects_corrupt_encrypted_and_scanned_pdfs() -> None:
    with pytest.raises(CorruptDocumentError, match="valid PDF"):
        await parse_document("broken.pdf", b"not actually a pdf file")

    with pytest.raises(EncryptedPDFError, match="Password-protected PDF"):
        await parse_document("locked.pdf", _make_encrypted_pdf())

    with pytest.raises(ScannedPDFNoTextError, match="scanned image-only PDFs require OCR"):
        await parse_document("scan.pdf", _make_blank_pdf())


def test_whisper_no_speech_prob_and_condition_on_previous_text_guard() -> None:
    filtered = _collect_segments_text(
        [
            SimpleNamespace(text="breathing noise hallucination", no_speech_prob=0.82),
            SimpleNamespace(text="What does SC-7(4) require?", no_speech_prob=0.14),
        ]
    )
    assert filtered == "What does SC-7(4) require?"

    recorded_kwargs: list[dict] = []

    class RecordingWhisper:
        def transcribe(self, audio, **kwargs):
            recorded_kwargs.append(kwargs)
            return [SimpleNamespace(text="What does SC-7(4) require?", no_speech_prob=0.1)], SimpleNamespace(language="en")

    t = np.linspace(0, 1.0, 16000, dtype=np.float32)
    wav_bytes = _make_wav_bytes(0.2 * np.sin(2 * np.pi * 440.0 * t))
    svc = STTService(provider="faster_whisper")
    svc._model = RecordingWhisper()
    text, lang = svc._transcribe_whisper_sync(wav_bytes, "mic.wav", None)
    assert text == "What does SC-7(4) require?"
    assert lang == "en"
    assert recorded_kwargs[0]["condition_on_previous_text"] is False
    assert recorded_kwargs[0]["vad_filter"] is True


def test_catalog_detection_empty_corpus_and_long_paste_condensation() -> None:
    assert is_catalog_inventory_query("What documents are uploaded?") is True
    assert is_catalog_inventory_query("What files are in here?") is True
    assert is_catalog_inventory_query("List all policies in the knowledge base") is True
    assert is_catalog_inventory_query("कौन-कौन सी फाइलें अपलोड हैं?") is True
    assert is_catalog_inventory_query("কী কী নথি আপলোড করা আছে?") is True
    # Must NOT match factual questions about document content
    assert is_catalog_inventory_query("What does NIST SP 800-53 say about files?") is False

    empty_ui, empty_tts = build_empty_corpus_openui("en")
    assert "No Documents Indexed Yet" in empty_ui
    assert "upload" in empty_tts.lower()

    cat_ui, cat_tts = build_catalog_openui(
        [{"filename": "NIST.SP.800-53r5.pdf", "language": "en", "page_count": 492, "chunk_count": 1200}],
        corpus_version=217,
        lang="en",
    )
    assert "Table([" in cat_ui
    assert "NIST.SP.800-53r5.pdf" in cat_ui
    assert "492p" in cat_ui
    assert "1 documents" in cat_tts

    long_contract = ("Standard indemnification and vendor governance boilerplate clause. " * 45).strip()
    trailing_q = "Does control SC-7(4) allow unmonitored external telecom bypass under this clause?"
    full_paste = f"{long_contract}\n\n{trailing_q}"
    condensed = condense_long_query_for_retrieval(full_paste, max_chars=1200)
    assert len(condensed) <= 1200
    assert "SC-7(4)" in condensed
    assert "unmonitored external telecom bypass" in condensed


@pytest.mark.asyncio
async def test_live_upload_validation_catalog_chat_and_ws_heartbeat() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    ws_url = base_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws/chat"

    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        # Corrupt PDF -> clean 400 JSON
        r_bad = await client.post(
            "/api/documents/upload",
            files={"files": ("corrupt.pdf", b"not-a-pdf", "application/pdf")},
        )
        assert r_bad.status_code == 400
        assert "valid PDF" in r_bad.json()["detail"]

        # Encrypted PDF -> clean 400 JSON
        r_enc = await client.post(
            "/api/documents/upload",
            files={"files": ("locked.pdf", _make_encrypted_pdf(), "application/pdf")},
        )
        assert r_enc.status_code == 400
        assert "Password-protected" in r_enc.json()["detail"]

        # Scanned blank PDF -> clean 422 JSON
        r_scan = await client.post(
            "/api/documents/upload",
            files={"files": ("scanned.pdf", _make_blank_pdf(), "application/pdf")},
        )
        assert r_scan.status_code == 422
        assert "OCR" in r_scan.json()["detail"]

        # Catalog query returns live inventory at $0.00 cost
        r_cat = await client.post(
            "/api/chat",
            json={"query": "What documents are uploaded?", "lang": "en"},
        )
        assert r_cat.status_code == 200
        cat_data = r_cat.json()
        assert cat_data["telemetry"]["estimated_usd"] == 0.0
        assert "Table([" in cat_data["openui"]

    # WebSocket ping/pong keepalive heartbeat
    import websockets
    import json

    async with websockets.connect(ws_url) as ws:
        await ws.send(json.dumps({"type": "ping", "ts": 987654}))
        raw = await ws.recv()
        msg = json.loads(raw)
        assert msg["type"] == "pong"
        assert msg["ts"] == 987654
