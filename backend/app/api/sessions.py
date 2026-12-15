"""REST endpoints for persistent multi-turn chat history sessions."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request

from app.core.sessions import delete_session, get_session_detail, list_sessions

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


@router.get("")
async def get_sessions(request: Request, limit: int = 50) -> dict:
    """List recent persistent chat sessions ordered by last activity."""
    pool = request.app.state.db_pool
    sessions = await list_sessions(pool, limit=limit)
    return {"sessions": sessions, "total": len(sessions)}


@router.get("/{session_id}")
async def get_session(request: Request, session_id: str) -> dict:
    """Fetch a single chat session and its chronological user/assistant turns."""
    try:
        uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid session UUID.") from exc

    pool = request.app.state.db_pool
    detail = await get_session_detail(pool, session_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Chat session not found.")
    return detail


@router.delete("/{session_id}")
async def remove_session(request: Request, session_id: str) -> dict:
    """Delete a persistent chat session and its messages."""
    try:
        uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid session UUID.") from exc

    pool = request.app.state.db_pool
    deleted = await delete_session(pool, session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat session not found.")
    return {"deleted": True, "id": session_id}
