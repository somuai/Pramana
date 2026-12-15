"""Tests for persistent chat sessions, query rewriting, inline PDF viewer streaming, STT decode, and 300p needle RAG."""

from __future__ import annotations

import io
import os
import uuid
import wave

import httpx
import numpy as np
import pymupdf
import pytest

from app.retrieval.hybrid import extract_needle_tokens, reciprocal_rank_fusion
from app.voice.stt import _decode_audio_mono_16k


def _build_pdf_bytes(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((50, 72), text)
    return doc.tobytes()


def test_stt_pyav_real_wav_decode_avoids_metadata_errors() -> None:
    buf = io.BytesIO()
    samples = (np.sin(np.linspace(0, 200, 16000)) * 8000).astype(np.int16)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(samples.tobytes())

    decoded = _decode_audio_mono_16k(buf.getvalue())
    assert decoded.dtype == np.float32
    assert decoded.ndim == 1
    assert decoded.size >= 15000


def test_needle_token_extraction_and_lexical_rrf_boost() -> None:
    needles = extract_needle_tokens(
        'Look up NIST control AC-2(1), AWS check FND05-BP04, and "Tier-0 RPO" requirements.'
    )
    assert "AC-2(1)" in needles
    assert "FND05-BP04" in needles
    assert "Tier-0 RPO" in needles

    dense_rows = [
        {
            "id": uuid.uuid4(),
            "document_id": uuid.uuid4(),
            "doc_name": "a.pdf",
            "page_number": 1,
            "section_title": "Intro",
            "chunk_index": 0,
            "content": "General security principles.",
            "contextual_content": "General security principles.",
        }
    ]
    needle_id = uuid.uuid4()
    lexical_rows = [
        {
            "id": needle_id,
            "document_id": uuid.uuid4(),
            "doc_name": "nist.pdf",
            "page_number": 214,
            "section_title": "AC-2(1)",
            "chunk_index": 0,
            "content": "Control AC-2(1) mandates automated account management.",
            "contextual_content": "Control AC-2(1) mandates automated account management.",
        }
    ]
    fused = reciprocal_rank_fusion(
        dense_rows,
        lexical_rows,
        lexical_weight=1.6,
    )
    assert fused[0].chunk_id == str(needle_id)


@pytest.mark.asyncio
async def test_chat_sessions_persistence_and_followup_query_rewriting() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    session_id = str(uuid.uuid4())

    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        turn1 = await client.post(
            "/api/chat",
            json={
                "query": "What is the privileged admin SSO session lifetime and mandatory MFA?",
                "lang": "en",
                "pipeline_mode": "optimized",
                "session_id": session_id,
            },
        )
        assert turn1.status_code == 200, turn1.text
        t1_data = turn1.json()
        assert t1_data["telemetry"]["session_id"] == session_id
        assert t1_data["telemetry"]["rewritten_query"] is None

        # Multi-turn follow-up uses prior turn context for standalone search query
        turn2 = await client.post(
            "/api/chat",
            json={
                "query": "What about standard SSO, and compare both?",
                "lang": "en",
                "pipeline_mode": "optimized",
                "session_id": session_id,
            },
        )
        assert turn2.status_code == 200, turn2.text
        t2_data = turn2.json()
        assert t2_data["telemetry"]["rewritten_query"]
        assert "SSO" in t2_data["telemetry"]["rewritten_query"]

        # Verify persistent session list and detail history endpoints
        list_resp = await client.get("/api/sessions")
        assert list_resp.status_code == 200
        assert any(s["id"] == session_id for s in list_resp.json()["sessions"])

        detail_resp = await client.get(f"/api/sessions/{session_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert len(detail["messages"]) == 4  # 2 user + 2 assistant turns
        assert detail["messages"][0]["role"] == "user"
        assert detail["messages"][1]["role"] == "assistant"
        assert detail["messages"][1]["openui_raw"]

        # Clean delete
        del_resp = await client.delete(f"/api/sessions/{session_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True

        gone = await client.get(f"/api/sessions/{session_id}")
        assert gone.status_code == 404


@pytest.mark.asyncio
async def test_document_inline_pdf_streaming_and_needle_sibling_context() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    unique_tag = uuid.uuid4().hex[:6].upper()
    code_needle = f"ZZ-{unique_tag}"

    # Build a synthetic multi-page enterprise PDF with deep sibling paragraphs on page 12
    pages = [
        f"Enterprise Compliance Manual Page {i}: Routine baseline appendix notes {unique_tag}."
        for i in range(1, 12)
    ]
    long_p12 = (
        f"Section {code_needle}: Automated Account Provisioning Schedule.\n\n"
        + ("Filler compliance audit methodology sentence for chunk separation. " * 45)
        + f"\n\nRequirement {code_needle}: Every production service token MUST expire within 180 minutes "
        "and rotate automatically under Zero Trust IAM governance.\n\n"
        + ("Supporting table footnote explaining service token audit trails and KMS key IDs. " * 12)
    )
    pages.append(long_p12)
    pdf_bytes = _build_pdf_bytes(pages)

    async with httpx.AsyncClient(base_url=base_url, timeout=60.0) as client:
        up = await client.post(
            "/api/documents/upload",
            files={"files": (f"enterprise_needle_{unique_tag}.pdf", pdf_bytes, "application/pdf")},
        )
        assert up.status_code == 200, up.text
        doc_id = up.json()["documents"][0]["id"]

        try:
            # Verify inline PDF file streaming endpoint
            file_resp = await client.get(f"/api/documents/{doc_id}/file")
            assert file_resp.status_code == 200
            assert "application/pdf" in file_resp.headers.get("content-type", "")
            assert "inline" in file_resp.headers.get("content-disposition", "")
            assert file_resp.content.startswith(b"%PDF-")

            # Scoped needle query on exact alphanumeric code
            chat_resp = await client.post(
                "/api/chat",
                json={
                    "query": f"What does {code_needle} require for service token expiration?",
                    "lang": "en",
                    "pipeline_mode": "optimized",
                    "document_ids": [doc_id],
                },
            )
            assert chat_resp.status_code == 200, chat_resp.text
            cites = chat_resp.json()["citations"]
            assert cites
            assert any(
                c["page_number"] == 12 and code_needle in c["content"]
                for c in cites
            )
        finally:
            await client.delete(f"/api/documents/{doc_id}")
