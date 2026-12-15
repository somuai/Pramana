"""Persistent multi-turn chat sessions and message history storage."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

import asyncpg
import structlog

logger = structlog.get_logger(__name__)


@dataclass(slots=True)
class HistoryTurn:
    """Lightweight prior user/assistant turn metadata for follow-up rewriting."""

    role: str
    content: str


def derive_session_title(first_query: str, max_len: int = 64) -> str:
    """Create a concise readable title from the user's opening prompt."""
    clean = " ".join(first_query.split()).strip()
    if not clean:
        return "Untitled conversation"
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


async def get_recent_history_turns(
    pool: asyncpg.Pool,
    session_id: str | None,
    limit_turns: int = 4,
) -> list[HistoryTurn]:
    """Fetch up to `limit_turns` recent turns (2 * limit_turns messages) chronologically."""
    if not session_id:
        return []
    try:
        sid = uuid.UUID(session_id)
    except ValueError:
        return []

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT role, content
            FROM (
                SELECT role, content, created_at
                FROM chat_messages
                WHERE session_id = $1
                ORDER BY created_at DESC
                LIMIT $2
            ) sub
            ORDER BY created_at ASC
            """,
            sid,
            max(1, limit_turns) * 2,
        )
    return [HistoryTurn(role=r["role"], content=r["content"]) for r in rows]


async def persist_turn_pair(
    pool: asyncpg.Pool,
    *,
    session_id: str | None,
    user_query: str,
    assistant_summary: str,
    openui_raw: str,
    citations: list[dict[str, Any]],
    telemetry: dict[str, Any],
) -> str:
    """Create session if missing and atomically persist user + assistant turn rows."""
    try:
        sid = uuid.UUID(session_id) if session_id else uuid.uuid4()
    except ValueError:
        sid = uuid.uuid4()

    title = derive_session_title(user_query)
    citations_json = json.dumps(citations, ensure_ascii=False)
    telemetry_json = json.dumps(telemetry, ensure_ascii=False)

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO chat_sessions (id, title)
                VALUES ($1, $2)
                ON CONFLICT (id) DO UPDATE
                SET updated_at = NOW()
                """,
                sid,
                title,
            )
            await conn.execute(
                """
                INSERT INTO chat_messages (id, session_id, role, content)
                VALUES ($1, $2, 'user', $3)
                """,
                uuid.uuid4(),
                sid,
                user_query,
            )
            await conn.execute(
                """
                INSERT INTO chat_messages (
                    id, session_id, role, content, openui_raw, citations_json, telemetry_json
                )
                VALUES ($1, $2, 'assistant', $3, $4, $5::jsonb, $6::jsonb)
                """,
                uuid.uuid4(),
                sid,
                assistant_summary,
                openui_raw,
                citations_json,
                telemetry_json,
            )
            await conn.execute(
                "UPDATE chat_sessions SET updated_at = NOW() WHERE id = $1",
                sid,
            )
    return str(sid)


async def list_sessions(pool: asyncpg.Pool, limit: int = 50) -> list[dict[str, Any]]:
    """List recent chat sessions with turn counts ordered newest first."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT s.id, s.title, s.created_at, s.updated_at,
                   COUNT(m.id) AS message_count
            FROM chat_sessions s
            LEFT JOIN chat_messages m ON m.session_id = s.id
            GROUP BY s.id
            ORDER BY s.updated_at DESC
            LIMIT $1
            """,
            min(max(1, limit), 100),
        )
    return [
        {
            "id": str(r["id"]),
            "title": r["title"],
            "message_count": int(r["message_count"] or 0),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "updated_at": r["updated_at"].isoformat() if r["updated_at"] else None,
        }
        for r in rows
    ]


async def get_session_detail(
    pool: asyncpg.Pool, session_id: str
) -> dict[str, Any] | None:
    """Fetch session metadata and all ordered messages."""
    sid = uuid.UUID(session_id)
    async with pool.acquire() as conn:
        sess = await conn.fetchrow(
            "SELECT id, title, created_at, updated_at FROM chat_sessions WHERE id = $1",
            sid,
        )
        if sess is None:
            return None

        msgs = await conn.fetch(
            """
            SELECT id, session_id, role, content, openui_raw, citations_json, telemetry_json, created_at
            FROM chat_messages
            WHERE session_id = $1
            ORDER BY created_at ASC
            """,
            sid,
        )

    formatted_msgs: list[dict[str, Any]] = []
    for m in msgs:
        citations_val = m["citations_json"]
        if isinstance(citations_val, str):
            citations_val = json.loads(citations_val)
        telemetry_val = m["telemetry_json"]
        if isinstance(telemetry_val, str):
            telemetry_val = json.loads(telemetry_val)
        formatted_msgs.append(
            {
                "id": str(m["id"]),
                "session_id": str(m["session_id"]),
                "role": m["role"],
                "content": m["content"],
                "openui_raw": m["openui_raw"],
                "citations": citations_val or [],
                "telemetry": telemetry_val,
                "created_at": m["created_at"].isoformat() if m["created_at"] else None,
            }
        )

    return {
        "id": str(sess["id"]),
        "title": sess["title"],
        "created_at": sess["created_at"].isoformat() if sess["created_at"] else None,
        "updated_at": sess["updated_at"].isoformat() if sess["updated_at"] else None,
        "messages": formatted_msgs,
    }


async def delete_session(pool: asyncpg.Pool, session_id: str) -> bool:
    """Delete a chat session and cascade-delete its messages."""
    sid = uuid.UUID(session_id)
    async with pool.acquire() as conn:
        deleted = await conn.fetchval(
            "DELETE FROM chat_sessions WHERE id = $1 RETURNING id",
            sid,
        )
    return deleted is not None
