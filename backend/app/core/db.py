"""Strict async PostgreSQL 17 + pgvector connection pool and schema checks."""

from __future__ import annotations

import asyncpg
import structlog
from pgvector.asyncpg import register_vector

logger = structlog.get_logger(__name__)


async def _init_connection(conn: asyncpg.Connection) -> None:
    """Register pgvector codecs (including HalfVector) on every pooled connection."""
    await register_vector(conn)


async def create_db_pool(database_url: str) -> asyncpg.Pool:
    """Create the asyncpg connection pool with pgvector codecs registered."""
    pool = await asyncpg.create_pool(
        dsn=database_url,
        min_size=2,
        max_size=20,
        init=_init_connection,
        command_timeout=120.0,
    )
    return pool


async def ensure_session_tables(pool: asyncpg.Pool) -> None:
    """Idempotently create chat_sessions & chat_messages tables on startup."""
    ddl = """
    CREATE TABLE IF NOT EXISTS chat_sessions (
        id UUID PRIMARY KEY,
        title TEXT NOT NULL,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        updated_at TIMESTAMPTZ DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS chat_messages (
        id UUID PRIMARY KEY,
        session_id UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        openui_raw TEXT,
        citations_json JSONB,
        telemetry_json JSONB,
        created_at TIMESTAMPTZ DEFAULT NOW()
    );

    CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated_at
        ON chat_sessions (updated_at DESC);

    CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created
        ON chat_messages (session_id, created_at ASC);
    """
    async with pool.acquire() as conn:
        await conn.execute(ddl)
    logger.info("chat_session_tables_verified")


async def verify_schema_embedding_dim(pool: asyncpg.Pool, expected_dim: int) -> None:
    """Fail fast on startup if chunks.embedding does not match halfvec(expected_dim)."""
    query = """
        SELECT format_type(a.atttypid, a.atttypmod) AS col_type
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relname = 'chunks'
          AND a.attname = 'embedding'
          AND NOT a.attisdropped;
    """
    async with pool.acquire() as conn:
        col_type = await conn.fetchval(query)

    expected_type = f"halfvec({expected_dim})"
    if col_type != expected_type:
        raise RuntimeError(
            f"Startup schema verification failed: chunks.embedding is '{col_type}', "
            f"expected '{expected_type}' to match active embedder."
        )
    logger.info("schema_embedding_dim_verified", col_type=col_type)


async def get_corpus_version(pool: asyncpg.Pool) -> int:
    """Fetch current atomic corpus_version from corpus_state."""
    async with pool.acquire() as conn:
        version = await conn.fetchval(
            "SELECT corpus_version FROM corpus_state WHERE id = 1"
        )
    return int(version or 1)


async def check_db_health(pool: asyncpg.Pool) -> bool:
    """Return True if PostgreSQL pool can execute a trivial query."""
    async with pool.acquire() as conn:
        val = await conn.fetchval("SELECT 1")
    return val == 1
