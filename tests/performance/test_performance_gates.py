"""Performance gate tests: AsyncDynamicBatcher coalescing, 10-user concurrency, P95 >= 20% reduction."""

from __future__ import annotations

import asyncio
import math
import os
import time

import httpx
import pytest

from app.core.batcher import AsyncDynamicBatcher
from app.core.config import get_settings
from app.core.db import create_db_pool, get_corpus_version
from app.core.redis import create_redis_client

_DISTINCT_COLD_QUERIES: tuple[tuple[str, str], ...] = (
    ("What is the privileged admin SSO session lifetime and FIDO2 MFA policy?", "en"),
    ("What are the Tier-0 RPO and RTO objectives and Sev-1 RCA deadline?", "en"),
    ("Why does Pramana use pgvector halfvec instead of OpenSearch Serverless?", "en"),
    ("What is the remote work home office ergonomics stipend and internet allowance?", "en"),
    ("What encryption and subprocessor notice period apply to Tier-1 vendors?", "en"),
    ("Compare Starter, Growth, and Enterprise API rate limits and uptime SLAs.", "en"),
    ("What MacBook hardware do Engineering hires receive and when is MDM wipe issued?", "en"),
    ("How long are WORM audit logs retained and what is the GDPR DSAR SLA?", "en"),
    ("What are the canary rollout stages and Friday production deploy freeze window?", "en"),
    ("मातृत्व अवकाश कितने सप्ताह का है और दैनिक यात्रा भोजन सीमा क्या है?", "hi"),
)


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[idx]


async def _clear_versioned_cache() -> None:
    settings = get_settings()
    pool = await create_db_pool(settings.database_url)
    redis_client = create_redis_client(settings.redis_url)
    try:
        version = await get_corpus_version(pool)
        keys = await redis_client.keys(f"v{version}:*")
        if keys:
            await redis_client.delete(*keys)
    finally:
        await redis_client.aclose()
        await pool.close()


@pytest.mark.asyncio
async def test_dynamic_batcher_coalescing_proof() -> None:
    embed_batches: list[int] = []
    rerank_batches: list[int] = []

    def _embed_fn(items: list[str]) -> list[list[float]]:
        embed_batches.append(len(items))
        time.sleep(0.01)
        return [[0.25] * 8 for _ in items]

    def _rerank_fn(pairs: list[tuple[str, str]]) -> list[float]:
        rerank_batches.append(len(pairs))
        time.sleep(0.01)
        return [0.8 for _ in pairs]

    embed_batcher = AsyncDynamicBatcher(
        _embed_fn, max_batch_size=16, max_wait_ms=15, name="perf-embed"
    )
    rerank_batcher = AsyncDynamicBatcher(
        _rerank_fn, max_batch_size=64, max_wait_ms=15, name="perf-rerank"
    )

    try:
        emb_results = await asyncio.gather(*(embed_batcher.submit(f"query-{i}") for i in range(12)))
        assert max(r.batch_size for r in emb_results) > 1
        assert max(embed_batches) <= 16

        rr_tasks = [
            rerank_batcher.submit_many([(f"q-{u}", f"doc-{d}") for d in range(20)])
            for u in range(3)
        ]
        rr_results = await asyncio.gather(*rr_tasks)
        flat_rr = [item for sub in rr_results for item in sub]
        assert len(flat_rr) == 60
        assert max(r.batch_size for r in flat_rr) > 1
        assert max(rerank_batches) <= 64
    finally:
        await embed_batcher.close()
        await rerank_batcher.close()


@pytest.mark.asyncio
async def test_10_concurrent_users_api_chat_success_rate() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    queries = [
        ("What is the privileged admin SSO session lifetime?", "en"),
        ("What is the OpenSearch Serverless minimum monthly cost?", "en"),
        ("कर्मचारियों को कितने अर्जित अवकाश मिलते हैं?", "hi"),
        ("প্রিভিলেজড অ্যাডমিন সেশনের মেয়াদ কত ঘণ্টা?", "bn"),
        ("What are the Tier-0 RPO and RTO targets?", "en"),
        ("What is the domestic travel meal reimbursement cap?", "en"),
        ("What is the GDPR DSAR fulfillment SLA?", "en"),
        ("What triggers an automatic canary rollback?", "en"),
        ("घरेलू यात्रा दैनिक भत्ता सीमा क्या है?", "hi"),
        ("ক্যানারি রোলআউট ধাপগুলো কী কী?", "bn"),
    ]

    async def _run_user(client: httpx.AsyncClient, user_idx: int) -> list[bool]:
        ok_flags: list[bool] = []
        for offset in range(10):
            q_text, lang = queries[(user_idx + offset) % len(queries)]
            resp = await client.post(
                "/api/chat",
                json={"query": q_text, "lang": lang, "pipeline_mode": "optimized"},
            )
            ok = resp.status_code == 200 and "AnswerProse(" in resp.json().get("openui", "")
            ok_flags.append(ok)
        return ok_flags

    limits = httpx.Limits(max_connections=32, max_keepalive_connections=16)
    bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
    headers = {"X-Benchmark-Run": bypass_token} if bypass_token else {}
    async with httpx.AsyncClient(
        base_url=base_url, timeout=60.0, limits=limits, headers=headers
    ) as client:
        per_user = await asyncio.gather(*(_run_user(client, idx) for idx in range(10)))

    flat = [flag for flags in per_user for flag in flags]
    assert len(flat) == 100
    success_rate = sum(1 for f in flat if f) / len(flat)
    assert success_rate >= 0.99, f"Expected >=99% success rate, got {success_rate:.2%}"


@pytest.mark.asyncio
async def test_optimized_vs_baseline_p95_cold_and_warm_cache() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    limits = httpx.Limits(max_connections=32, max_keepalive_connections=16)

    async def _timed_post(
        client: httpx.AsyncClient,
        query: str,
        lang: str,
        mode: str,
    ) -> tuple[float, dict]:
        t0 = time.perf_counter()
        resp = await client.post(
            "/api/chat",
            json={"query": query, "lang": lang, "pipeline_mode": mode},
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert resp.status_code == 200, resp.text
        return elapsed_ms, resp.json()

    async def _run_batch(
        client: httpx.AsyncClient,
        mode: str,
        concurrency: int = 4,
    ) -> list[tuple[float, dict]]:
        sem = asyncio.Semaphore(concurrency)

        async def _guarded(query: str, lang: str) -> tuple[float, dict]:
            async with sem:
                return await _timed_post(client, query, lang, mode)

        return list(
            await asyncio.gather(
                *(_guarded(q, lang) for q, lang in _DISTINCT_COLD_QUERIES)
            )
        )

    bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
    headers = {"X-Benchmark-Run": bypass_token} if bypass_token else {}
    async with httpx.AsyncClient(
        base_url=base_url, timeout=90.0, limits=limits, headers=headers
    ) as client:
        # Warm HTTP/DB/ONNX connections before timing
        await _timed_post(client, _DISTINCT_COLD_QUERIES[0][0], "en", "baseline")

        # 1. Cold-cache P95 comparison at concurrency=1 (isolates pipeline optimization from CPU core saturation)
        await _clear_versioned_cache()
        baseline_cold_results = await _run_batch(client, "baseline", concurrency=1)
        for _, payload in baseline_cold_results:
            assert payload["telemetry"]["cache_tier"] is None

        await _clear_versioned_cache()
        optimized_cold_results = await _run_batch(client, "optimized", concurrency=1)
        for _, payload in optimized_cold_results:
            assert payload["telemetry"]["cache_tier"] is None

        baseline_cold_pipe_p95 = _p95(
            [
                float(p["telemetry"]["retrieval_ms"]) + float(p["telemetry"]["rerank_ms"])
                for _, p in baseline_cold_results
            ]
        )
        optimized_cold_pipe_p95 = _p95(
            [
                float(p["telemetry"]["retrieval_ms"]) + float(p["telemetry"]["rerank_ms"])
                for _, p in optimized_cold_results
            ]
        )
        cold_pipe_reduction = (
            baseline_cold_pipe_p95 - optimized_cold_pipe_p95
        ) / baseline_cold_pipe_p95
        assert cold_pipe_reduction >= 0.20, (
            f"Cold-cache pipeline P95 reduction {cold_pipe_reduction:.1%} < 20% "
            f"(baseline={baseline_cold_pipe_p95:.1f}ms, optimized={optimized_cold_pipe_p95:.1f}ms)"
        )

        # 2. Concurrent cold-cache pass proving live AsyncDynamicBatcher coalescing on /api/chat
        await _clear_versioned_cache()
        concurrent_cold_results = await _run_batch(client, "optimized", concurrency=4)
        for _, payload in concurrent_cold_results:
            assert payload["telemetry"]["cache_tier"] is None
        assert max(p["telemetry"]["batch_size"] for _, p in concurrent_cold_results) > 1

        # 3. Warm-cache P95 comparison under concurrency=4 (cache populated by optimized cold runs)
        baseline_warm_results = await _run_batch(client, "baseline", concurrency=4)
        optimized_warm_results = await _run_batch(client, "optimized", concurrency=4)
        for _, payload in optimized_warm_results:
            assert payload["telemetry"]["cache_tier"] in ("tier1_exact", "tier2_semantic")

        baseline_warm_p95 = _p95([ms for ms, _ in baseline_warm_results])
        optimized_warm_p95 = _p95([ms for ms, _ in optimized_warm_results])
        warm_reduction = (baseline_warm_p95 - optimized_warm_p95) / baseline_warm_p95
        assert warm_reduction >= 0.20, (
            f"Warm-cache P95 reduction {warm_reduction:.1%} < 20% "
            f"(baseline={baseline_warm_p95:.1f}ms, optimized={optimized_warm_p95:.1f}ms)"
        )
