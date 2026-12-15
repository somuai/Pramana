"""Milestone 1 regression guards: DB schema, 'simple' FTS, dim check, provider fail-fast."""

from __future__ import annotations

import os

import httpx
import pytest

from app.core.config import Settings, resolve_llm_provider
from app.core.db import create_db_pool, verify_schema_embedding_dim


def test_explicit_provider_fails_fast_when_credentials_missing(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "missing_config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "missing_creds"))
    for var in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_PROFILE",
        "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
    ):
        monkeypatch.delenv(var, raising=False)

    bedrock_cfg = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
        LLM_PROVIDER="bedrock",
    )
    with pytest.raises(RuntimeError, match="LLM_PROVIDER=bedrock"):
        resolve_llm_provider(bedrock_cfg)

    gemini_cfg = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
        LLM_PROVIDER="gemini",
        GEMINI_API_KEY="",
    )
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        resolve_llm_provider(gemini_cfg)

    auto_cfg = Settings(
        DATABASE_URL="postgresql://u:p@localhost:5432/db",
        REDIS_URL="redis://localhost:6379/0",
        LLM_PROVIDER="auto",
        GEMINI_API_KEY="",
    )
    assert resolve_llm_provider(auto_cfg) == "mock"


@pytest.mark.asyncio
async def test_startup_embedding_dimension_guard_and_indic_fts_schema() -> None:
    db_url = os.environ["DATABASE_URL"]
    pool = await create_db_pool(db_url)
    try:
        # Must succeed for 384
        await verify_schema_embedding_dim(pool, 384)

        # Must fail fast on mismatch
        with pytest.raises(RuntimeError, match="dimension|expected 'halfvec\\(768\\)'"):
            await verify_schema_embedding_dim(pool, 768)

        async with pool.acquire() as conn:
            # Verify 'simple' FTS expression in generated column (never 'english')
            gen_expr = await conn.fetchval(
                """
                SELECT pg_get_expr(d.adbin, d.adrelid)
                FROM pg_attribute a
                JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                JOIN pg_class c ON c.oid = a.attrelid
                WHERE c.relname = 'chunks' AND a.attname = 'tsv'
                """
            )
            assert gen_expr is not None
            assert "simple" in gen_expr.lower()
            assert "english" not in gen_expr.lower()

            # Verify extensions and indexes exist
            exts = {
                r["extname"]
                for r in await conn.fetch("SELECT extname FROM pg_extension")
            }
            assert {"vector", "pg_trgm"}.issubset(exts)

            indexes = {
                r["indexname"]: r["indexdef"]
                for r in await conn.fetch(
                    "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'chunks'"
                )
            }
            assert "halfvec_cosine_ops" in indexes["idx_chunks_embedding_hnsw"]
            assert "gin (tsv)" in indexes["idx_chunks_tsv_gin"].lower()
            assert "gin_trgm_ops" in indexes["idx_chunks_content_trgm"].lower()
    finally:
        await pool.close()


@pytest.mark.asyncio
async def test_health_and_request_id_propagation() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        resp = await client.get("/health", headers={"X-Request-ID": "m1-trace-check-001"})
        assert resp.status_code == 200
        assert resp.headers.get("X-Request-ID") == "m1-trace-check-001"
        payload = resp.json()
        assert payload["status"] == "healthy"
        assert payload["db"] is True
        assert payload["redis"] is True
        assert payload["embedding_dim"] == 384
        assert payload["document_count"] >= 14
