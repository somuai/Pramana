"""Milestone 1 functional tests: parsing, chunking, SHA-256 idempotency, and seed corpus."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import fitz
import httpx
import pytest

from app.ingestion.chunker import chunk_document
from app.ingestion.parser import detect_script_language, parse_document
from scripts.generate_seed_corpus import (
    SEED_DOCUMENTS,
    generate_corpus,
    validate_seed_corpus,
)


def test_script_language_detection() -> None:
    assert detect_script_language("Enterprise security policy requires FIDO2 MFA.") == "en"
    assert detect_script_language("सभी पूर्णकालिक कर्मचारियों को प्रति वर्ष 18 अवकाश मिलते हैं।") == "hi"
    assert detect_script_language("প্রমাণ এন্টারপ্রাইজের সকল কর্মীদের জন্য MFA বাধ্যতামূলক।") == "bn"


@pytest.mark.asyncio
async def test_txt_parsing_and_contextual_chunking() -> None:
    sample = (
        "# Multilingual Security Guide\n"
        "[PAGE 1]\n"
        "## 1. Access Rules\n"
        "All staff must enroll FIDO2 keys.\n\n"
        "[PAGE 2]\n"
        "## 2. Session Timeouts\n"
        "Admin sessions expire after 2 hours.\n"
    ).encode("utf-8")

    parsed = await parse_document("security_guide.txt", sample)
    assert parsed.file_type == "txt"
    assert parsed.page_count == 2
    assert parsed.language == "en"
    assert parsed.sections[0].page_number == 1
    assert parsed.sections[0].section_title == "1. Access Rules"
    assert parsed.sections[1].page_number == 2
    assert parsed.sections[1].section_title == "2. Session Timeouts"

    chunks = chunk_document(parsed)
    assert len(chunks) == 2
    assert chunks[0].contextual_content.startswith(
        "Document: security_guide.txt | Page: 1 | Section: 1. Access Rules\n"
    )
    assert chunks[1].contextual_content.startswith(
        "Document: security_guide.txt | Page: 2 | Section: 2. Session Timeouts\n"
    )


@pytest.mark.asyncio
async def test_pdf_header_footer_stripping_and_unicode_scripts() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        out_dir = Path(tmpdir)
        files = generate_corpus(out_dir, force=True)
        assert len(files) == 14
        assert len(SEED_DOCUMENTS) == 14

        # Inspect English multi-page PDF header/footer stripping
        en_pdf = (out_dir / "01_infosec_access_control_policy.pdf").read_bytes()
        parsed_en = await parse_document("01_infosec_access_control_policy.pdf", en_pdf)
        assert parsed_en.page_count == 3
        assert parsed_en.language == "en"
        joined_en = "\n".join(s.text for s in parsed_en.sections)
        assert "INFOSEC-POL-001" not in joined_en
        assert "FIDO2" in joined_en

        # Inspect Hindi PDF extraction via HarfBuzz + Noto Sans Devanagari
        hi_pdf = (out_dir / "11_karmachari_avkash_vyay_niti.pdf").read_bytes()
        parsed_hi = await parse_document("11_karmachari_avkash_vyay_niti.pdf", hi_pdf)
        assert parsed_hi.language == "hi"
        assert parsed_hi.page_count == 2
        joined_hi = "\n".join(s.text for s in parsed_hi.sections)
        assert "अवकाश" in joined_hi

        # Inspect Bengali PDF extraction via HarfBuzz + Noto Sans Bengali
        bn_pdf = (out_dir / "13_tathya_suraksha_niti.pdf").read_bytes()
        parsed_bn = await parse_document("13_tathya_suraksha_niti.pdf", bn_pdf)
        assert parsed_bn.language == "bn"
        assert parsed_bn.page_count == 2
        joined_bn = "\n".join(s.text for s in parsed_bn.sections)
        assert "বাধ্যতামূলক" in joined_bn


@pytest.mark.asyncio
async def test_api_upload_idempotency_and_delete_bumps_corpus_version() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    unique_body = (
        "[PAGE 1]\n"
        "## Test Idempotency Section\n"
        "Temporary verification document for Milestone 1 SHA-256 idempotency gate.\n"
    ).encode("utf-8")

    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        before = (await client.get("/api/documents")).json()
        assert before["total"] >= 14
        v_initial = before["corpus_version"]

        # First upload creates doc and bumps corpus_version
        resp1 = await client.post(
            "/api/documents/upload",
            files=[("files", ("milestone1_probe.txt", unique_body, "text/plain"))],
        )
        assert resp1.status_code == 200, resp1.text
        data1 = resp1.json()
        doc_id = data1["documents"][0]["id"]
        assert data1["documents"][0]["deduplicated"] is False
        assert data1["corpus_version"] == v_initial + 1

        # Second identical upload returns existing doc without bumping corpus_version
        resp2 = await client.post(
            "/api/documents/upload",
            files=[("files", ("milestone1_probe.txt", unique_body, "text/plain"))],
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["documents"][0]["id"] == doc_id
        assert data2["documents"][0]["deduplicated"] is True
        assert data2["corpus_version"] == v_initial + 1

        # Delete removes doc and bumps corpus_version again
        del_resp = await client.delete(f"/api/documents/{doc_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["deleted"] is True
        assert del_resp.json()["corpus_version"] == v_initial + 2


@pytest.mark.asyncio
async def test_deterministic_14_doc_seed_corpus_generation_and_facts(tmp_path: Path) -> None:
    import hashlib

    lang_counts = {"en": 0, "hi": 0, "bn": 0}
    for seed in SEED_DOCUMENTS:
        lang_counts[seed.language] += 1
    assert lang_counts == {"en": 10, "hi": 2, "bn": 2}
    assert len(SEED_DOCUMENTS) == 14

    # Validate deterministic generation into repository data/corpus/
    repo_corpus = Path(__file__).resolve().parents[2] / "data" / "corpus"
    if not repo_corpus.exists() and Path("/app/data/corpus").exists():
        repo_corpus = Path("/app/data/corpus")
    generated = generate_corpus(repo_corpus, force=False)
    assert len(generated) == 14
    verified = validate_seed_corpus(repo_corpus)
    assert len(verified) == 14

    # Generate twice into isolated temp dirs and verify determinism + parsed facts across all 14 docs
    run_a = tmp_path / "run_a"
    run_b = tmp_path / "run_b"
    files_a = generate_corpus(run_a, force=True)
    files_b = generate_corpus(run_b, force=True)
    assert [p.name for p in files_a] == [s.filename for s in SEED_DOCUMENTS]
    assert [p.name for p in files_b] == [s.filename for s in SEED_DOCUMENTS]

    for seed, path_a, path_b in zip(SEED_DOCUMENTS, files_a, files_b, strict=True):
        bytes_a = path_a.read_bytes()
        bytes_b = path_b.read_bytes()
        if seed.filename.endswith(".txt"):
            assert hashlib.sha256(bytes_a).hexdigest() == hashlib.sha256(bytes_b).hexdigest()

        parsed_a = await parse_document(seed.filename, bytes_a)
        parsed_b = await parse_document(seed.filename, bytes_b)

        assert parsed_a.language == seed.language
        assert parsed_a.page_count == len(seed.pages)
        assert [(s.page_number, s.section_title, s.text) for s in parsed_a.sections] == [
            (s.page_number, s.section_title, s.text) for s in parsed_b.sections
        ]
        # Verify every page's heading and factual paragraphs are preserved
        full_text = "\n".join(s.text for s in parsed_a.sections)
        section_titles = {s.section_title for s in parsed_a.sections}
        for page in seed.pages:
            assert any(page.heading in title for title in section_titles)
            assert page.paragraphs[0][:30] in full_text
