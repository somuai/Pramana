"""HTTP REST endpoints for chat inference, OpenUI manifest, and query telemetry."""

from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.generation.openui_schema import get_openui_schema_manifest
from app.generation.pipeline import run_rag_pipeline

router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=4000)
    lang: Literal["auto", "en", "hi", "bn"] = "auto"
    pipeline_mode: Literal["optimized", "baseline"] | None = None
    model_preference: Literal["auto", "bedrock", "gemini", "mock"] | None = None
    document_ids: list[str] | None = None
    session_id: str | None = None


@router.post("/chat")
async def chat_endpoint(
    request: Request,
    body: ChatRequest,
    x_pipeline_mode: Literal["optimized", "baseline"] | None = Header(
        default=None, alias="X-Pipeline-Mode"
    ),
) -> dict:
    """Execute the full RAG pipeline over HTTP for evals, benchmarks, and REST clients."""
    mode = body.pipeline_mode or x_pipeline_mode or request.app.state.settings.pipeline_mode
    try:
        res = await run_rag_pipeline(
            pool=request.app.state.db_pool,
            cache=request.app.state.cache,
            embedder=request.app.state.embedder,
            reranker=request.app.state.reranker,
            llm_provider=request.app.state.llm_provider,
            llm_providers=getattr(request.app.state, "llm_providers", None),
            settings=request.app.state.settings,
            query=body.query,
            lang_override=None if body.lang == "auto" else body.lang,
            pipeline_mode=mode,
            model_preference=body.model_preference,
            document_ids=body.document_ids,
            session_id=body.session_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, TimeoutError) as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Upstream LLM service temporarily unavailable: {exc}",
            headers={"Retry-After": "2"},
        ) from exc

    return {
        "openui": res.openui_text,
        "spoken_clauses": res.spoken_clauses,
        "citations": res.citations,
        "verified_citations": res.verified_citations,
        "stripped_citations": res.stripped_citations,
        "telemetry": asdict(res.telemetry),
    }


@router.get("/openui/schema")
async def openui_schema() -> dict:
    """Expose canonical backend OpenUI component schema manifest."""
    return get_openui_schema_manifest()


@router.get("/metrics")
async def query_metrics(request: Request, limit: int = 50) -> dict:
    """Return recent query telemetry logs and aggregate latency/cost metrics."""
    pool = request.app.state.db_pool
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT request_id, pipeline_mode, query_text, detected_lang, abstained,
                   cache_tier, retrieval_ms, rerank_ms, ttft_ms, ttfa_ms, total_ms,
                   batch_size, queue_wait_ms, tokens_in, tokens_out, estimated_usd, created_at
            FROM query_logs
            ORDER BY created_at DESC
            LIMIT $1
            """,
            min(max(1, limit), 500),
        )
    return {
        "logs": [
            {
                **dict(r),
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ]
    }
