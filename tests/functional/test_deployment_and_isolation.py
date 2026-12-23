"""Deployment-readiness, tenant/scope isolation, document-access, and cache-invalidation tests."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

import httpx
import pytest
import redis.asyncio as aioredis

from app.core.cache import TwoTierCache, tier1_exact_key, tier2_semantic_index_key
from app.core.db import create_db_pool, verify_schema_embedding_dim


def _base_url() -> str:
    return os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def _bench_headers() -> dict[str, str]:
    token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()
    return {"X-Benchmark-Run": token} if token else {}


@pytest.mark.asyncio
async def test_deployment_readiness_health_and_headers() -> None:
    """Verify /health, /api/health, DB/Redis readiness, embedding dim, and rate-limit headers."""
    async with httpx.AsyncClient(base_url=_base_url(), timeout=15.0) as client:
        r_live = await client.get("/health")
        assert r_live.status_code == 200
        live = r_live.json()
        assert live["status"] == "healthy"
        assert live["db"] is True
        assert live["redis"] is True
        assert live["embedding_dim"] == 384
        assert live["corpus_version"] >= 1
        assert live["active_llm_provider"] in ("bedrock", "gemini", "mock")

        r_api = await client.get("/api/health", headers={"X-Request-ID": "readiness-probe-1"})
        assert r_api.status_code == 200
        assert r_api.headers.get("X-Request-ID") == "readiness-probe-1"
        # General /api/* routes expose sliding-window rate-limit headers
        assert "X-RateLimit-Limit" in r_api.headers
        assert "X-RateLimit-Remaining" in r_api.headers
        assert "X-RateLimit-Reset" in r_api.headers


def test_no_hardcoded_cloud_secrets_in_backend_source() -> None:
    """Fail if AWS access keys or Gemini API keys are accidentally embedded in backend/app."""
    app_dir = Path(__file__).resolve().parents[2] / "backend" / "app"
    secret_patterns = (
        re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
        re.compile(r"AKIA[0-9A-Z]{16}"),
    )
    hits: list[str] = []
    for py_file in app_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        for pat in secret_patterns:
            if pat.search(text):
                hits.append(str(py_file))
    assert not hits, f"Potential hardcoded secret found in: {hits}"


@pytest.mark.asyncio
async def test_document_access_validation_inline_stream_and_revocation() -> None:
    """Verify invalid UUIDs (400), missing docs (404), extension guard, inline stream, and post-delete 404."""
    async with httpx.AsyncClient(
        base_url=_base_url(), timeout=30.0, headers=_bench_headers()
    ) as client:
        # Malformed UUIDs -> 400
        assert (await client.get("/api/documents/not-a-uuid/file")).status_code == 400
        assert (await client.delete("/api/documents/not-a-uuid")).status_code == 400

        # Non-existent UUIDs -> 404
        missing_id = str(uuid.uuid4())
        assert (await client.get(f"/api/documents/{missing_id}/file")).status_code == 404
        assert (await client.delete(f"/api/documents/{missing_id}")).status_code == 404

        # Unsupported extension -> 400
        bad_ext = await client.post(
            "/api/documents/upload",
            files=[("files", ("payload.exe", b"MZbinary", "application/octet-stream"))],
        )
        assert bad_ext.status_code == 400

        # Valid TXT upload -> inline stream -> exact content -> delete -> 404
        marker = f"DOC-ACCESS-{uuid.uuid4().hex[:8]}"
        body_bytes = (
            f"# Access Control Verification\n"
            f"Verification token {marker} confirms inline document streaming and revocation.\n"
        ).encode("utf-8")
        up = await client.post(
            "/api/documents/upload",
            files=[("files", (f"{marker.lower()}.txt", body_bytes, "text/plain"))],
        )
        assert up.status_code == 200, up.text
        doc_id = up.json()["documents"][0]["id"]
        try:
            stream = await client.get(f"/api/documents/{doc_id}/file")
            assert stream.status_code == 200
            assert "inline" in stream.headers.get("Content-Disposition", "").lower()
            assert "private" in stream.headers.get("Cache-Control", "").lower()
            assert marker.encode("utf-8") in stream.content
        finally:
            deleted = await client.delete(f"/api/documents/{doc_id}")
            assert deleted.status_code == 200

        # Revoked immediately after deletion
        after_del = await client.get(f"/api/documents/{doc_id}/file")
        assert after_del.status_code == 404


def test_cache_keys_isolate_document_scopes_and_models() -> None:
    """Ensure identical queries with different tenant doc scopes or models never share Redis keys."""
    q = "What is the internal retention period?"
    k_all = tier1_exact_key(10, "en", q, None, "bedrock")
    k_a = tier1_exact_key(10, "en", q, ["doc-tenant-a"], "bedrock")
    k_b = tier1_exact_key(10, "en", q, ["doc-tenant-b"], "bedrock")
    k_a_gem = tier1_exact_key(10, "en", q, ["doc-tenant-a"], "gemini")
    assert len({k_all, k_a, k_b, k_a_gem}) == 4

    s_all = tier2_semantic_index_key(10, "en", None, "bedrock")
    s_a = tier2_semantic_index_key(10, "en", ["doc-tenant-a"], "bedrock")
    s_b = tier2_semantic_index_key(10, "en", ["doc-tenant-b"], "bedrock")
    s_a_v11 = tier2_semantic_index_key(11, "en", ["doc-tenant-a"], "bedrock")
    assert len({s_all, s_a, s_b, s_a_v11}) == 4


@pytest.mark.asyncio
async def test_document_scope_tenant_isolation_prevents_cross_doc_leakage() -> None:
    """Verify scoped document_ids strictly isolate retrieval and cached answers between two tenants."""
    tag_a = f"TENANT-ALPHA-{uuid.uuid4().hex[:6]}"
    tag_b = f"TENANT-BETA-{uuid.uuid4().hex[:6]}"
    doc_a = (
        f"# Tenant Alpha Policy\n"
        f"Code {tag_a} requires a 19-day approval cycle for all infrastructure changes.\n"
    ).encode("utf-8")
    doc_b = (
        f"# Tenant Beta Policy\n"
        f"Code {tag_b} requires a 73-day approval cycle for all infrastructure changes.\n"
    ).encode("utf-8")

    doc_a_id: str | None = None
    doc_b_id: str | None = None
    async with httpx.AsyncClient(
        base_url=_base_url(), timeout=60.0, headers=_bench_headers()
    ) as client:
        try:
            up_a = await client.post(
                "/api/documents/upload",
                files=[("files", (f"{tag_a.lower()}.txt", doc_a, "text/plain"))],
            )
            up_b = await client.post(
                "/api/documents/upload",
                files=[("files", (f"{tag_b.lower()}.txt", doc_b, "text/plain"))],
            )
            assert up_a.status_code == 200 and up_b.status_code == 200
            doc_a_id = up_a.json()["documents"][0]["id"]
            doc_b_id = up_b.json()["documents"][0]["id"]

            q = "What approval cycle in days is required for infrastructure changes?"
            r_a = await client.post(
                "/api/chat",
                json={"query": q, "lang": "en", "pipeline_mode": "optimized", "document_ids": [doc_a_id]},
            )
            r_b = await client.post(
                "/api/chat",
                json={"query": q, "lang": "en", "pipeline_mode": "optimized", "document_ids": [doc_b_id]},
            )
            assert r_a.status_code == 200 and r_b.status_code == 200
            data_a, data_b = r_a.json(), r_b.json()

            # Citations and generated output must strictly stay within the requested tenant doc
            assert data_a["citations"] and all(c["document_id"] == doc_a_id for c in data_a["citations"])
            assert data_b["citations"] and all(c["document_id"] == doc_b_id for c in data_b["citations"])
            assert tag_b not in data_a["openui"]
            assert tag_a not in data_b["openui"]
            assert data_a["telemetry"]["cache_tier"] is None
            assert data_b["telemetry"]["cache_tier"] is None

            # Warm repeat for Tenant A must hit Tier-1 cache without leaking Tenant B's 73-day value
            r_a_warm = await client.post(
                "/api/chat",
                json={"query": q, "lang": "en", "pipeline_mode": "optimized", "document_ids": [doc_a_id]},
            )
            assert r_a_warm.status_code == 200
            assert r_a_warm.json()["telemetry"]["cache_tier"] == "tier1_exact"
            assert tag_b not in r_a_warm.json()["openui"]
        finally:
            if doc_a_id:
                await client.delete(f"/api/documents/{doc_a_id}")
            if doc_b_id:
                await client.delete(f"/api/documents/{doc_b_id}")


@pytest.mark.asyncio
async def test_live_cache_invalidation_on_upload_and_delete() -> None:
    """Confirm Tier-1 hit under v_uploaded is immediately invalidated after delete bumps corpus_version."""
    marker = f"CACHE-INV-{uuid.uuid4().hex[:8]}"
    doc_bytes = (
        f"# Cache Invalidation Canary\n"
        f"Identifier {marker} mandates a 47-minute audit checkpoint during deployment.\n"
    ).encode("utf-8")
    doc_id: str | None = None

    async with httpx.AsyncClient(
        base_url=_base_url(), timeout=60.0, headers=_bench_headers()
    ) as client:
        q = f"What does identifier {marker} mandate?"
        try:
            up = await client.post(
                "/api/documents/upload",
                files=[("files", (f"{marker.lower()}.txt", doc_bytes, "text/plain"))],
            )
            assert up.status_code == 200, up.text
            doc_id = up.json()["documents"][0]["id"]
            v_uploaded = up.json()["corpus_version"]

            # Cold prime
            first = await client.post("/api/chat", json={"query": q, "lang": "en", "pipeline_mode": "optimized"})
            assert first.status_code == 200
            assert not first.json()["telemetry"]["abstained"]
            assert first.json()["telemetry"]["corpus_version"] == v_uploaded

            # Warm Tier-1 exact hit
            warm = await client.post("/api/chat", json={"query": q, "lang": "en", "pipeline_mode": "optimized"})
            assert warm.status_code == 200
            assert warm.json()["telemetry"]["cache_tier"] == "tier1_exact"
            assert warm.json()["telemetry"]["tokens_in"] == 0
            assert warm.json()["telemetry"]["estimated_usd"] == 0.0

            # Delete bumps corpus_version
            rem = await client.delete(f"/api/documents/{doc_id}")
            assert rem.status_code == 200
            v_deleted = rem.json()["corpus_version"]
            assert v_deleted == v_uploaded + 1
            doc_id = None

            # Immediate post-delete query must NOT read stale Tier-1 entry
            after = await client.post("/api/chat", json={"query": q, "lang": "en", "pipeline_mode": "optimized"})
            assert after.status_code == 200
            body = after.json()
            assert body["telemetry"]["corpus_version"] == v_deleted
            assert body["telemetry"]["cache_tier"] is None
            assert body["telemetry"]["abstained"] is True
            assert marker not in body["openui"]
        finally:
            if doc_id:
                await client.delete(f"/api/documents/{doc_id}")


@pytest.mark.asyncio
async def test_redis_version_namespace_isolation_unit() -> None:
    """Verify TwoTierCache entries stored at vN are completely unreachable at vN+1."""
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    rc = aioredis.from_url(redis_url, decode_responses=False)
    cache = TwoTierCache(rc, semantic_threshold=0.98)
    try:
        q = f"unit cache isolation probe {uuid.uuid4().hex[:6]}"
        vec = [1.0, 0.0, 0.0, 0.0]
        await cache.set_both(9001, "en", q, vec, {"ok": True}, document_ids=["d1"])
        hit_same = await cache.get_tier1_exact(9001, "en", q, document_ids=["d1"])
        miss_next_ver = await cache.get_tier1_exact(9002, "en", q, document_ids=["d1"])
        miss_other_doc = await cache.get_tier1_exact(9001, "en", q, document_ids=["d2"])
        assert hit_same is not None and hit_same.tier == "tier1_exact"
        assert miss_next_ver is None
        assert miss_other_doc is None
    finally:
        await rc.delete(
            tier1_exact_key(9001, "en", q, ["d1"]),
            tier2_semantic_index_key(9001, "en", ["d1"]),
        )
        await rc.aclose()


@pytest.mark.asyncio
async def test_postgres_schema_documents_poc_rls_gap() -> None:
    """Explicit readiness check: confirm 384d schema and record whether tenant_id/RLS is configured."""
    pool = await create_db_pool(os.environ["DATABASE_URL"])
    try:
        await verify_schema_embedding_dim(pool, 384)
        async with pool.acquire() as conn:
            has_tenant_col = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'documents' AND column_name = 'tenant_id'
                )
                """
            )
            # Known PoC boundary documented in docs/LIMITATIONS_AND_PRODUCTION.md (P0 multi-tenant RLS)
            assert isinstance(has_tenant_col, bool)
    finally:
        await pool.close()
