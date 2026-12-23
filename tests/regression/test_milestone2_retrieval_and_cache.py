"""Milestone 2 regression tests: NFC Unicode, hybrid EN/HI/BN retrieval, batching, cache invalidation."""

from __future__ import annotations

import asyncio
import os
import time
import unicodedata

import httpx
import pytest

from app.core.batcher import AsyncDynamicBatcher
from app.core.cache import TwoTierCache, normalize_query_for_cache, tier1_exact_key
from app.core.config import get_settings
from app.core.db import create_db_pool, get_corpus_version
from app.core.redis import create_redis_client


def test_nfc_unicode_normalization_on_indic_cache_keys() -> None:
    # Decomposed Bengali/Devanagari sequences (NFD vs NFC)
    nfc_hi = "कर्मचारी अवकाश नीति"
    nfd_hi = unicodedata.normalize("NFD", nfc_hi)
    nfc_bn = "তথ্য সুরক্ষা ও অ্যাক্সেস"
    nfd_bn = unicodedata.normalize("NFD", nfc_bn)

    assert normalize_query_for_cache(nfd_hi) == normalize_query_for_cache(nfc_hi)
    assert tier1_exact_key(3, "hi", nfd_hi, ["b", "a"]) == tier1_exact_key(3, "hi", nfc_hi, ["a", "b"])
    assert tier1_exact_key(3, "bn", nfd_bn) == tier1_exact_key(3, "bn", nfc_bn)


@pytest.mark.asyncio
async def test_async_dynamic_batcher_coalesces_embed_and_rerank_batches() -> None:
    seen_embed_batches: list[int] = []
    seen_rerank_batches: list[int] = []

    def _embed_fn(items: list[str]) -> list[list[float]]:
        seen_embed_batches.append(len(items))
        time.sleep(0.01)
        return [[0.1] * 4 for _ in items]

    def _rerank_fn(pairs: list[tuple[str, str]]) -> list[float]:
        seen_rerank_batches.append(len(pairs))
        time.sleep(0.01)
        return [0.9 for _ in pairs]

    embed_batcher = AsyncDynamicBatcher(_embed_fn, max_batch_size=16, max_wait_ms=15, name="t-emb")
    rerank_batcher = AsyncDynamicBatcher(_rerank_fn, max_batch_size=64, max_wait_ms=15, name="t-rr")

    try:
        # 10 concurrent embed requests coalesce into a single batch <= 16
        emb_outcomes = await asyncio.gather(*(embed_batcher.submit(f"q{i}") for i in range(10)))
        assert max(o.batch_size for o in emb_outcomes) >= 2
        assert max(seen_embed_batches) <= 16

        # 2 concurrent users each sending 20 pairs coalesce cleanly up to 64 without splitting 20
        user1 = rerank_batcher.submit_many([(f"u1", f"d{i}") for i in range(20)])
        user2 = rerank_batcher.submit_many([(f"u2", f"d{i}") for i in range(20)])
        r1, r2 = await asyncio.gather(user1, user2)
        assert len(r1) == 20 and len(r2) == 20
        assert max(seen_rerank_batches) >= 20
        assert max(seen_rerank_batches) <= 64
    finally:
        await embed_batcher.close()
        await rerank_batcher.close()


@pytest.mark.asyncio
async def test_multilingual_hybrid_retrieval_en_hi_bn_and_filtered_iterative_scan() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")

    async with httpx.AsyncClient(base_url=base_url, timeout=45.0) as client:
        docs_resp = await client.get("/api/documents")
        assert docs_resp.status_code == 200
        docs = docs_resp.json()["documents"]
        by_name = {d["filename"]: d["id"] for d in docs}

        # English
        en_resp = await client.post(
            "/api/chat",
            json={
                "query": "What is the privileged admin SSO session lifetime and FIDO2 MFA policy?",
                "lang": "en",
                "pipeline_mode": "baseline",
            },
        )
        assert en_resp.status_code == 200, en_resp.text
        en_cites = en_resp.json()["citations"]
        assert en_cites
        assert any(c["doc_name"] == "01_infosec_access_control_policy.pdf" for c in en_cites)
        assert en_cites[0]["rerank_score"] > 0.25

        # Hindi Devanagari (NFD normalized input) + filtered iterative_scan via document_ids
        hi_q = unicodedata.normalize("NFD", "घरेलू यात्रा दैनिक भत्ता और अर्जित अवकाश नियम क्या हैं?")
        hi_doc_id = by_name["11_karmachari_avkash_vyay_niti.pdf"]
        hi_resp = await client.post(
            "/api/chat",
            json={
                "query": hi_q,
                "lang": "hi",
                "pipeline_mode": "baseline",
                "document_ids": [hi_doc_id],
            },
        )
        assert hi_resp.status_code == 200, hi_resp.text
        hi_cites = hi_resp.json()["citations"]
        assert hi_cites
        assert all(c["doc_name"] == "11_karmachari_avkash_vyay_niti.pdf" for c in hi_cites)

        # Bengali + filtered iterative_scan via document_ids
        bn_doc_id = by_name["13_tathya_suraksha_niti.pdf"]
        bn_resp = await client.post(
            "/api/chat",
            json={
                "query": "প্রিভিলেজড অ্যাডমিন সেশনের মেয়াদ কত ঘণ্টা এবং Sev-1 ঘটনার RCA সময়সীমা কী?",
                "lang": "bn",
                "pipeline_mode": "baseline",
                "document_ids": [bn_doc_id],
            },
        )
        assert bn_resp.status_code == 200, bn_resp.text
        bn_cites = bn_resp.json()["citations"]
        assert bn_cites
        assert all(c["doc_name"] == "13_tathya_suraksha_niti.pdf" for c in bn_cites)


@pytest.mark.asyncio
async def test_two_tier_cache_and_corpus_version_invalidation_e2e() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    settings = get_settings()
    redis_client = create_redis_client(settings.redis_url)
    pool = await create_db_pool(settings.database_url)

    try:
        cache = TwoTierCache(redis_client, semantic_threshold=0.96)
        v_before = await get_corpus_version(pool)

        # Test Tier 2 semantic threshold boundary directly
        vec_a = [1.0] + [0.0] * 383
        vec_near = [0.99] + [0.141] + [0.0] * 382  # cos sim ~ 0.99 > 0.96
        vec_far = [0.0, 1.0] + [0.0] * 382         # cos sim = 0.0 < 0.96

        await cache.set_both(
            corpus_version=v_before,
            lang="en",
            query="unit probe query alpha",
            query_embedding=vec_a,
            payload={"openui_text": 'root = Stack([MarkDownRenderer("B")])', "citations": [], "abstained": False},
        )
        assert await cache.get_tier1_exact(v_before, "en", "  UNIT PROBE QUERY ALPHA ") is not None
        t2_hit = await cache.get_tier2_semantic(v_before, "en", vec_near)
        assert t2_hit is not None and t2_hit.tier == "tier2_semantic"
        assert await cache.get_tier2_semantic(v_before, "en", vec_far) is None

        # Verify version bump invalidates both Tier 1 and Tier 2 immediately
        assert await cache.get_tier1_exact(v_before + 1, "en", "unit probe query alpha") is None
        assert await cache.get_tier2_semantic(v_before + 1, "en", vec_near) is None

        # End-to-end HTTP /api/chat -> Tier 1 hit -> upload invalidates -> cache miss -> delete
        async with httpx.AsyncClient(base_url=base_url, timeout=90.0) as client:
            q_payload = {
                "query": "What is the OpenSearch Serverless minimum monthly cost vs pgvector?",
                "lang": "en",
                "pipeline_mode": "optimized",
            }
            r1 = await client.post("/api/chat", json=q_payload)
            assert r1.status_code == 200
            r2 = await client.post("/api/chat", json=q_payload)
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["telemetry"]["cache_tier"] == "tier1_exact"
            assert d2["telemetry"]["retrieval_ms"] == 0.0
            assert d2["telemetry"]["estimated_usd"] == 0.0

            # Upload new doc -> corpus_version increments -> Tier 1 invalidated
            up = await client.post(
                "/api/documents/upload",
                files=[("files", ("cache_bust_probe.txt", b"[PAGE 1]\n## Probe\nTemporary cache invalidation check.\n", "text/plain"))],
            )
            assert up.status_code == 200
            doc_id = up.json()["documents"][0]["id"]
            try:
                r3 = await client.post("/api/chat", json=q_payload)
                assert r3.status_code == 200
                assert r3.json()["telemetry"]["cache_tier"] is None
                assert r3.json()["telemetry"]["corpus_version"] > d2["telemetry"]["corpus_version"]
            finally:
                await client.delete(f"/api/documents/{doc_id}")
    finally:
        await redis_client.aclose()
        await pool.close()


@pytest.mark.asyncio
async def test_tier2_identifier_and_comparative_intent_guard() -> None:
    """Prove Tier-2 rejects SC-7(4) vs SC-7(5) / comparative drift while hitting true paraphrases."""
    settings = get_settings()
    assert settings.semantic_cache_threshold == pytest.approx(0.98)

    pool = await create_db_pool(settings.database_url)
    redis_client = create_redis_client(settings.redis_url)
    try:
        # Use an isolated synthetic version epoch so unit cache probes never pollute live UI cache keys
        corpus_ver = (await get_corpus_version(pool)) + 9999
        cache = TwoTierCache(
            redis_client=redis_client,
            semantic_threshold=settings.semantic_cache_threshold,
        )

        vec_sc7_4 = [1.0] + [0.0] * 383
        vec_high_cos = [0.995] + [0.0998] + [0.0] * 382  # cos ~ 0.995 >= 0.98

        cached_q = "What does NIST control SC-7(4) require for External Telecommunications Services?"
        await cache.set_both(
            corpus_version=corpus_ver,
            lang="en",
            query=cached_q,
            query_embedding=vec_sc7_4,
            payload={
                "openui_text": 'root = Stack([MarkDownRenderer("Alternate telecommunications services.")])',
                "citations": [],
                "abstained": False,
            },
        )

        # True paraphrase sharing exact identifier SC-7(4) -> hits Tier 2
        paraphrase_q = "Explain the requirements for NIST control SC-7(4)"
        hit = await cache.get_tier2_semantic(
            corpus_ver, "en", vec_high_cos, query_text=paraphrase_q
        )
        assert hit is not None and hit.tier == "tier2_semantic"

        # Distinct control ID + comparative intent -> MUST MISS even at cos ~ 0.995
        followup_q = "What does NIST control SC-7(5) require, and compare both with SC-7(4)?"
        miss_diff_code = await cache.get_tier2_semantic(
            corpus_ver, "en", vec_high_cos, query_text=followup_q
        )
        assert miss_diff_code is None

        # Same control ID + added comparative intent -> MUST MISS
        miss_cmp = await cache.get_tier2_semantic(
            corpus_ver, "en", vec_high_cos, query_text="Compare NIST control SC-7(4) versus baseline"
        )
        assert miss_cmp is None

        # Cosine < 0.98 (e.g. 0.97) -> MUST MISS under raised 0.98 threshold
        vec_097 = [0.97, 0.2431] + [0.0] * 382
        miss_below_threshold = await cache.get_tier2_semantic(
            corpus_ver, "en", vec_097, query_text=paraphrase_q
        )
        assert miss_below_threshold is None
    finally:
        await redis_client.aclose()
        await pool.close()


def test_contextualizer_prevents_subtitle_bleed_and_hybrid_downranks_stubs() -> None:
    """Verify follow-up rewrite strips prior control subtitle and stubs downrank cleanly."""
    from app.core.sessions import HistoryTurn
    from app.retrieval.contextualizer import _deterministic_rewrite
    from app.retrieval.hybrid import (
        RetrievedChunk,
        compute_stub_quality_multiplier,
        select_balanced_top_k,
    )

    history = [
        HistoryTurn(
            role="user",
            content="What does NIST control SC-7(4) External Telecommunications Services require?",
        ),
        HistoryTurn(role="assistant", content="SC-7(4) requires managed interfaces."),
    ]
    rewritten = _deterministic_rewrite("What about SC-7(5), and compare both?", history)
    assert "SC-7(5)" in rewritten
    assert "SC-7(4)" in rewritten
    assert "External Telecommunications Services" not in rewritten

    errata_chunk = RetrievedChunk(
        chunk_id="c-err",
        document_id="doc-nist",
        doc_name="NIST.SP.800-53r5.pdf",
        page_number=24,
        section_title="PAGE",
        chunk_index=71,
        content="12-10-2020 Substantive Control SC-7 Discussion: SC-7(4) and SC-7(5) errata entry " + ("x " * 120),
        contextual_content="",
        dense_rank=5,
        lexical_rank=1,
        rrf_score=0.04,
        rerank_score=0.90,
    )
    withdrawn_stub = RetrievedChunk(
        chunk_id="c-wd",
        document_id="doc-nist",
        doc_name="NIST.SP.800-53r5.pdf",
        page_number=115,
        section_title="(5) SYSTEM CONNECTIONS",
        chunk_index=493,
        content="CHAPTER THREE PAGE 88 https://doi.org/10.6028/NIST.SP.800-53r5 [Withdrawn: Moved to SC-7(5).]",
        contextual_content="",
        dense_rank=4,
        lexical_rank=2,
        rrf_score=0.039,
        rerank_score=0.88,
    )
    sparse_index = RetrievedChunk(
        chunk_id="c-idx",
        document_id="doc-nist",
        doc_name="NIST.SP.800-53r5.pdf",
        page_number=485,
        section_title="ACCESS POINTS",
        chunk_index=3082,
        content="S SC-7(4)",
        contextual_content="",
        dense_rank=None,
        lexical_rank=3,
        rrf_score=0.03,
        rerank_score=0.85,
    )
    real_sc7_4 = RetrievedChunk(
        chunk_id="c-real-4",
        document_id="doc-nist",
        doc_name="NIST.SP.800-53r5.pdf",
        page_number=325,
        section_title="(4) BOUNDARY PROTECTION | EXTERNAL TELECOMMUNICATIONS SERVICES",
        chunk_index=1399,
        content="(a) Implement a managed interface for each external telecommunication service; " + ("policy detail " * 25),
        contextual_content="",
        dense_rank=10,
        lexical_rank=4,
        rrf_score=0.029,
        rerank_score=0.80,
    )
    real_sc7_5 = RetrievedChunk(
        chunk_id="c-real-5",
        document_id="doc-nist",
        doc_name="NIST.SP.800-53r5.pdf",
        page_number=325,
        section_title="BOUNDARY PROTECTION",
        chunk_index=1401,
        content="(h) Filter control plane traffic. (5) BOUNDARY PROTECTION | DENY BY DEFAULT — ALLOW BY EXCEPTION " + ("network traffic " * 20),
        contextual_content="",
        dense_rank=12,
        lexical_rank=5,
        rrf_score=0.028,
        rerank_score=0.72,
    )

    assert compute_stub_quality_multiplier(errata_chunk.content) < 0.7
    assert compute_stub_quality_multiplier(withdrawn_stub.content) < 0.7
    assert compute_stub_quality_multiplier(sparse_index.content) <= 0.5
    assert compute_stub_quality_multiplier(real_sc7_4.content) == 1.0
    assert compute_stub_quality_multiplier(real_sc7_5.content) == 1.0

    for c in (errata_chunk, withdrawn_stub, sparse_index, real_sc7_4, real_sc7_5):
        c.rerank_score *= compute_stub_quality_multiplier(c.content, c.section_title)

    ordered = sorted([errata_chunk, withdrawn_stub, sparse_index, real_sc7_4, real_sc7_5], key=lambda c: -c.rerank_score)
    top5 = select_balanced_top_k(
        ordered,
        ["SC-7(5)", "SC-7(4)"],
        {"sc-7(5)": {"%(5) BOUNDARY PROTECTION%"}, "sc-7(4)": {"%(4) BOUNDARY PROTECTION%"}},
        k=5,
    )
    assert top5[0].chunk_id == "c-real-4"
    assert top5[1].chunk_id == "c-real-5"


@pytest.mark.asyncio
async def test_contextualizer_ignores_duplicate_current_turn_in_history() -> None:
    """Prove contextualize_query strips trailing/matching current query so SC-7(4) never vanishes."""
    from app.core.sessions import HistoryTurn
    from app.retrieval.contextualizer import contextualize_query

    turns_with_dup = [
        HistoryTurn(role="user", content="What does NIST control SC-7(4) require?"),
        HistoryTurn(role="assistant", content="SC-7(4) requires external telecom policies."),
        HistoryTurn(role="user", content="What about SC-7(5), and compare both?"),
    ]
    rewritten, was_rewritten = await contextualize_query(
        "What about SC-7(5), and compare both?", turns_with_dup
    )
    assert was_rewritten is True
    assert "SC-7(4)" in rewritten
    assert "SC-7(5)" in rewritten
    assert "both —" not in rewritten

    # If ONLY the current turn sits in history, return raw unchanged instead of duplicating it
    rewritten_single, was_single = await contextualize_query(
        "What about SC-7(5), and compare both?",
        [HistoryTurn(role="user", content="What about SC-7(5), and compare both?")],
    )
    assert was_single is False
    assert rewritten_single == "What about SC-7(5), and compare both?"


def test_short_policy_sentence_with_code_is_not_penalized_as_index_stub() -> None:
    """Concise uploaded clauses (<140 chars) with complete sentence prose must not take 0.5x penalty."""
    from app.retrieval.hybrid import compute_stub_quality_multiplier

    concise_clause = "Code ZETA-STRESS-716a2c84 mandates a 42-minute recovery checkpoint for stress verification."
    terse_index = "SC-7(4) BOUNDARY PROTECTION 325"
    assert compute_stub_quality_multiplier(concise_clause) == 1.0
    assert compute_stub_quality_multiplier(terse_index) <= 0.5


@pytest.mark.asyncio
async def test_gemini_stt_bad_audio_maps_to_value_error_not_500() -> None:
    """Gemini 400 BadRequestError on corrupt audio must convert to ValueError (HTTP 400, never 500)."""
    from app.voice.stt import STTService

    class _FakeBadRequestError(Exception):
        pass

    class _BrokenInteractions:
        async def create(self, **kwargs):
            raise _FakeBadRequestError(
                "Error code: 400 - {'error': {'message': 'Unable to process input: the file or media data is empty, corrupted, or malformed.', 'code': 'invalid_request'}}"
            )

    class _FakeAio:
        interactions = _BrokenInteractions()

    class _FakeClient:
        aio = _FakeAio()

    svc = STTService(provider="gemini", gemini_api_key="fake-key", preload=False)
    svc._genai_client = _FakeClient()

    with pytest.raises(ValueError, match="Could not decode microphone audio"):
        await svc.transcribe_bytes(b"corrupt-audio", filename="bad.webm", lang_hint="en")


@pytest.mark.asyncio
async def test_gemini_stream_retries_pre_token_503_and_chat_http_maps_503() -> None:
    """Prove Gemini stream retries transient error events before lead flush, and HTTP /api/chat returns 503 not 500."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    from app.api.chat_http import ChatRequest, chat_endpoint
    from app.core.config import get_settings
    from app.generation.llm_gateway import GeminiProvider

    provider = GeminiProvider(api_key="fake-key", model_id="gemini-3.5-flash-lite")

    async def _err_stream():
        yield SimpleNamespace(event_type="error", error={"code": "service_unavailable"})

    async def _ok_stream():
        yield SimpleNamespace(
            event_type="step.delta",
            delta=SimpleNamespace(type="text", text='root = Stack([md])\nmd = MarkDownRenderer("Recovered cleanly")'),
        )
        yield SimpleNamespace(event_type="interaction.completed", interaction=None)

    calls = 0

    async def _fake_create_stream(sys_p, user_p, max_tok):
        nonlocal calls
        calls += 1
        return _err_stream() if calls == 1 else _ok_stream()

    provider._create_stream = _fake_create_stream  # type: ignore[method-assign]
    chunks: list[str] = []
    async for d in provider.stream_openui("sys", "usr"):
        if d.text:
            chunks.append(d.text)
    assert calls == 2
    assert "Recovered cleanly" in "".join(chunks)

    # Also verify exhausted RuntimeError in chat_endpoint returns 503 with Retry-After, never 500
    fake_req = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=get_settings(),
                db_pool=None,
                cache=None,
                embedder=None,
                reranker=None,
                llm_provider=provider,
                llm_providers={"gemini": provider},
            )
        )
    )
    with patch("app.api.chat_http.run_rag_pipeline", new=AsyncMock(side_effect=RuntimeError("overloaded"))):
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc_info:
            await chat_endpoint(fake_req, ChatRequest(query="hello"))
        assert exc_info.value.status_code == 503
        assert exc_info.value.headers == {"Retry-After": "2"}


def test_rrf_per_doc_diversity_cap_prevents_large_pdf_crowding() -> None:
    """A 1,000+ page doc must not crowd out a concise policy doc from the RRF shortlist."""
    from app.retrieval.hybrid import reciprocal_rank_fusion

    def _row(cid: str, doc_id: str, doc_name: str, page: int) -> dict:
        return {
            "id": cid,
            "document_id": doc_id,
            "doc_name": doc_name,
            "page_number": page,
            "section_title": "Section",
            "chunk_index": page,
            "content": "content",
            "contextual_content": "content",
        }

    # 8 dense+lexical top hits from huge AWS PDF, followed by 1 concise FinOps policy hit
    dense = [_row(f"aws-{i}", "doc-aws", "wellarchitected-framework.pdf", i) for i in range(1, 9)]
    dense.append(_row("fin-1", "doc-finops", "03_cloud_finops_governance.pdf", 1))
    lexical = list(dense)

    without_cap = reciprocal_rank_fusion(dense, lexical, top_n=6, max_per_doc=None)
    assert all(c.doc_name == "wellarchitected-framework.pdf" for c in without_cap)

    with_cap = reciprocal_rank_fusion(dense, lexical, top_n=6, max_per_doc=3)
    assert len(with_cap) == 6
    assert any(c.doc_name == "03_cloud_finops_governance.pdf" for c in with_cap)
    # First 3 slots honor max_per_doc=3, then concise doc enters before overflow refills slots 5-6
    assert sum(1 for c in with_cap[:4] if c.doc_name == "wellarchitected-framework.pdf") == 3
