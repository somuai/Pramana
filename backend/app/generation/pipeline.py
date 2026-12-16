"""Unified async RAG pipeline: Two-Tier Cache -> Hybrid Retrieval -> Two-Stage OpenUI."""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import asyncpg
import structlog

from app.core.cache import TwoTierCache
from app.core.config import Settings
from app.core.db import get_corpus_version
from app.core.logging import get_tracer, request_id_ctx
from app.core.sessions import (
    get_recent_history_turns,
    persist_turn_pair,
)
from app.generation.abstention import build_abstention_openui, should_abstain_pre_llm
from app.generation.greeting import (
    analyze_greeting,
    build_catalog_openui,
    build_clarification_needed_openui,
    build_empty_corpus_openui,
    build_greeting_openui,
    is_catalog_inventory_query,
)
from app.generation.llm_gateway import (
    BaseLLMProvider,
    compute_cost_usd,
    select_llm_provider,
)
from app.generation.openui_prompt import OPENUI_SYSTEM_PROMPT_PREFIX, build_user_prompt
from app.generation.openui_stream import OpenUIStreamProcessor
from app.ingestion.service import list_documents
from app.retrieval.contextualizer import analyze_clarification, contextualize_query
from app.retrieval.embedder import EmbedderService
from app.retrieval.hybrid import (
    RetrievedChunk,
    condense_long_query_for_retrieval,
    hybrid_retrieve,
)
from app.retrieval.reranker import RerankerService
from app.voice.lang import detect_explicit_language_request, detect_query_language

logger = structlog.get_logger(__name__)
_tracer = get_tracer("pramana.pipeline")


@dataclass(slots=True)
class PipelineTelemetry:
    """Latency, batching, cache, and token cost telemetry for a query execution."""

    request_id: str
    pipeline_mode: str
    detected_lang: str
    corpus_version: int
    abstained: bool
    cache_tier: str | None
    retrieval_ms: float
    rerank_ms: float
    ttft_ms: float
    ttfa_ms: float | None
    total_ms: float
    batch_size: int
    queue_wait_ms: float
    tokens_in: int
    tokens_out: int
    estimated_usd: float
    provider: str
    model_id: str
    routing_reason: str | None = None
    session_id: str | None = None
    raw_query: str | None = None
    rewritten_query: str | None = None


@dataclass(slots=True)
class PipelineResult:
    """Materialized result of a complete RAG pipeline invocation."""

    openui_text: str
    spoken_clauses: list[str]
    citations: list[dict[str, Any]]
    verified_citations: list[dict[str, object]]
    stripped_citations: list[str]
    telemetry: PipelineTelemetry


def _serialize_citations(chunks: list[RetrievedChunk]) -> list[dict[str, Any]]:
    return [
        {
            "chunk_id": c.chunk_id,
            "document_id": c.document_id,
            "doc_name": c.doc_name,
            "page_number": c.page_number,
            "section_title": c.section_title,
            "chunk_index": c.chunk_index,
            "content": c.content,
            "dense_rank": c.dense_rank,
            "lexical_rank": c.lexical_rank,
            "rrf_score": round(c.rrf_score, 6),
            "rerank_score": round(c.rerank_score, 6),
        }
        for c in chunks
    ]


async def _get_indexed_doc_count(pool: asyncpg.Pool) -> int:
    """Return number of indexed documents; returns 1 on non-DB unit test mocks."""
    try:
        async with pool.acquire() as conn:
            val = await conn.fetchval("SELECT COUNT(*) FROM documents")
        return int(val or 0)
    except (TypeError, AttributeError):
        return 1


async def _log_query(
    pool: asyncpg.Pool,
    query_text: str,
    telemetry: PipelineTelemetry,
) -> None:
    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO query_logs (
                    id, request_id, pipeline_mode, query_text, detected_lang,
                    abstained, cache_tier, retrieval_ms, rerank_ms, ttft_ms,
                    ttfa_ms, total_ms, batch_size, queue_wait_ms, tokens_in,
                    tokens_out, estimated_usd
                )
                VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
                    $11, $12, $13, $14, $15, $16, $17
                )
                """,
                uuid.uuid4(),
                telemetry.request_id,
                telemetry.pipeline_mode,
                query_text,
                telemetry.detected_lang,
                telemetry.abstained,
                telemetry.cache_tier,
                telemetry.retrieval_ms,
                telemetry.rerank_ms,
                telemetry.ttft_ms,
                telemetry.ttfa_ms,
                telemetry.total_ms,
                telemetry.batch_size,
                telemetry.queue_wait_ms,
                telemetry.tokens_in,
                telemetry.tokens_out,
                telemetry.estimated_usd,
            )
    except Exception as exc:
        logger.warning("query_log_persist_failed", error=str(exc))


async def run_rag_pipeline(
    *,
    pool: asyncpg.Pool,
    cache: TwoTierCache,
    embedder: EmbedderService,
    reranker: RerankerService,
    llm_provider: BaseLLMProvider,
    settings: Settings,
    query: str,
    lang_override: str | None = None,
    pipeline_mode: Literal["optimized", "baseline"] | None = None,
    model_preference: Literal["auto", "bedrock", "gemini", "mock"] | None = None,
    llm_providers: Mapping[str, BaseLLMProvider] | None = None,
    document_ids: list[str] | None = None,
    session_id: str | None = None,
    on_stage: Callable[[str, str], Awaitable[None]] | None = None,
    on_citations: Callable[[list[dict[str, Any]]], Awaitable[None]] | None = None,
    on_ui_delta: Callable[[str], Awaitable[None]] | None = None,
    tts_queue: asyncio.Queue[str | None] | None = None,
) -> PipelineResult:
    """Run full RAG pipeline with two-tier versioned cache and two-stage grounding."""
    req_id = request_id_ctx.get()
    mode: Literal["optimized", "baseline"] = pipeline_mode or settings.pipeline_mode
    nfc_query = unicodedata.normalize("NFC", query).strip()
    if not nfc_query or not re.sub(r"[\W_]+", "", nfc_query, flags=re.UNICODE):
        raise ValueError("Please enter a clear question or select a document topic.")
    target_lang = detect_query_language(nfc_query, lang_override)
    model_scope = (
        model_preference
        if model_preference in ("bedrock", "gemini", "mock")
        else None
    )
    t_start = time.perf_counter()

    with _tracer.start_as_current_span("rag.pipeline") as span:
        span.set_attribute("pramana.request_id", req_id)
        span.set_attribute("pramana.pipeline_mode", mode)
        span.set_attribute("pramana.lang", target_lang)

        corpus_version = await get_corpus_version(pool)
        history_turns = await get_recent_history_turns(pool, session_id, limit_turns=4)
        initial_llm, initial_route_reason = select_llm_provider(
            model_preference=model_preference,
            default_provider=llm_provider,
            providers=dict(llm_providers or {}),
            query=nfc_query,
            lang=target_lang,
        )
        clarify_intent = analyze_clarification(nfc_query, history_turns)
        clarification_style: str | None = None
        if clarify_intent.is_clarification and clarify_intent.topic_query:
            retrieval_query = unicodedata.normalize("NFC", clarify_intent.topic_query)
            was_rewritten = True
            clarification_style = clarify_intent.style
        else:
            retrieval_query, was_rewritten = await contextualize_query(
                nfc_query, history_turns, llm_provider=initial_llm
            )

        explicit_req_lang = detect_explicit_language_request(nfc_query)
        if lang_override in ("en", "hi", "bn"):
            effective_lang = lang_override  # type: ignore[assignment]
        elif explicit_req_lang is not None:
            effective_lang = explicit_req_lang
        elif clarify_intent.is_clarification or target_lang in ("hi", "bn"):
            effective_lang = target_lang
        else:
            effective_lang = detect_query_language(retrieval_query, lang_override)
        target_lang = effective_lang
        rewritten_out = retrieval_query if was_rewritten else None

        # ------------------------------------------------------------------
        # Pure Greeting / Identity Short-Circuit ($0.00; zero effect on factual probes)
        # ------------------------------------------------------------------
        is_greeting, greeting_lang = analyze_greeting(nfc_query, lang_override)
        if is_greeting:
            if on_citations is not None:
                await on_citations([])
            openui_greet, greet_tts = build_greeting_openui(greeting_lang)
            ttft_ms = (time.perf_counter() - t_start) * 1000.0
            if on_ui_delta is not None:
                await on_ui_delta(openui_greet)
            if tts_queue is not None:
                await tts_queue.put(greet_tts)
                await tts_queue.put(None)
            total_ms = (time.perf_counter() - t_start) * 1000.0
            tel = PipelineTelemetry(
                request_id=req_id,
                pipeline_mode=mode,
                detected_lang=greeting_lang,
                corpus_version=corpus_version,
                abstained=False,
                cache_tier=None,
                retrieval_ms=0.0,
                rerank_ms=0.0,
                ttft_ms=round(ttft_ms, 2),
                ttfa_ms=None,
                total_ms=round(total_ms, 2),
                batch_size=1,
                queue_wait_ms=0.0,
                tokens_in=0,
                tokens_out=0,
                estimated_usd=0.0,
                provider=initial_llm.provider_name,
                model_id=initial_llm.model_id,
                routing_reason=initial_route_reason,
                session_id=session_id,
                raw_query=nfc_query,
                rewritten_query=None,
            )
            await _log_query(pool, nfc_query, tel)
            if session_id:
                await persist_turn_pair(
                    pool,
                    session_id=session_id,
                    user_query=nfc_query,
                    assistant_summary=greet_tts,
                    openui_raw=openui_greet,
                    citations=[],
                    telemetry=asdict(tel),
                )
            return PipelineResult(
                openui_text=openui_greet,
                spoken_clauses=[greet_tts],
                citations=[],
                verified_citations=[],
                stripped_citations=[],
                telemetry=tel,
            )

        # ------------------------------------------------------------------
        # Zero-History Clarification Prompt ($0.00; asks what topic to explain)
        # ------------------------------------------------------------------
        if clarify_intent.is_clarification and clarify_intent.needs_topic_prompt:
            if on_citations is not None:
                await on_citations([])
            openui_clarify, clarify_tts = build_clarification_needed_openui(target_lang)
            ttft_ms = (time.perf_counter() - t_start) * 1000.0
            if on_ui_delta is not None:
                await on_ui_delta(openui_clarify)
            if tts_queue is not None:
                await tts_queue.put(clarify_tts)
                await tts_queue.put(None)
            total_ms = (time.perf_counter() - t_start) * 1000.0
            tel = PipelineTelemetry(
                request_id=req_id,
                pipeline_mode=mode,
                detected_lang=target_lang,
                corpus_version=corpus_version,
                abstained=False,
                cache_tier=None,
                retrieval_ms=0.0,
                rerank_ms=0.0,
                ttft_ms=round(ttft_ms, 2),
                ttfa_ms=None,
                total_ms=round(total_ms, 2),
                batch_size=1,
                queue_wait_ms=0.0,
                tokens_in=0,
                tokens_out=0,
                estimated_usd=0.0,
                provider=initial_llm.provider_name,
                model_id=initial_llm.model_id,
                routing_reason=initial_route_reason,
                session_id=session_id,
                raw_query=nfc_query,
                rewritten_query=None,
            )
            await _log_query(pool, nfc_query, tel)
            if session_id:
                await persist_turn_pair(
                    pool,
                    session_id=session_id,
                    user_query=nfc_query,
                    assistant_summary=clarify_tts,
                    openui_raw=openui_clarify,
                    citations=[],
                    telemetry=asdict(tel),
                )
            return PipelineResult(
                openui_text=openui_clarify,
                spoken_clauses=[clarify_tts],
                citations=[],
                verified_citations=[],
                stripped_citations=[],
                telemetry=tel,
            )

        # ------------------------------------------------------------------
        # Empty Knowledge Base & Live Corpus Catalog Fast-Path ($0.00)
        # ------------------------------------------------------------------
        is_catalog = is_catalog_inventory_query(nfc_query)
        total_indexed_docs = await _get_indexed_doc_count(pool)
        if total_indexed_docs == 0 or is_catalog:
            docs_catalog, live_ver = await list_documents(pool)
            if not docs_catalog:
                openui_cat, cat_tts = build_empty_corpus_openui(target_lang)
            else:
                openui_cat, cat_tts = build_catalog_openui(
                    docs_catalog, live_ver, target_lang
                )
            if on_citations is not None:
                await on_citations([])
            ttft_ms = (time.perf_counter() - t_start) * 1000.0
            if on_ui_delta is not None:
                await on_ui_delta(openui_cat)
            if tts_queue is not None:
                await tts_queue.put(cat_tts)
                await tts_queue.put(None)
            total_ms = (time.perf_counter() - t_start) * 1000.0
            tel = PipelineTelemetry(
                request_id=req_id,
                pipeline_mode=mode,
                detected_lang=target_lang,
                corpus_version=corpus_version,
                abstained=False,
                cache_tier=None,
                retrieval_ms=0.0,
                rerank_ms=0.0,
                ttft_ms=round(ttft_ms, 2),
                ttfa_ms=None,
                total_ms=round(total_ms, 2),
                batch_size=1,
                queue_wait_ms=0.0,
                tokens_in=0,
                tokens_out=0,
                estimated_usd=0.0,
                provider=initial_llm.provider_name,
                model_id=initial_llm.model_id,
                routing_reason=initial_route_reason,
                session_id=session_id,
                raw_query=nfc_query,
                rewritten_query=None,
            )
            await _log_query(pool, nfc_query, tel)
            if session_id:
                await persist_turn_pair(
                    pool,
                    session_id=session_id,
                    user_query=nfc_query,
                    assistant_summary=cat_tts,
                    openui_raw=openui_cat,
                    citations=[],
                    telemetry=asdict(tel),
                )
            return PipelineResult(
                openui_text=openui_cat,
                spoken_clauses=[cat_tts],
                citations=[],
                verified_citations=[],
                stripped_citations=[],
                telemetry=tel,
            )

        # ------------------------------------------------------------------
        # Tier 1 Exact Cache (checked BEFORE embedding / DB / LLM)
        # ------------------------------------------------------------------
        if mode == "optimized" and clarification_style is None:
            if on_stage is not None:
                await on_stage("cache", "Checking Tier 1 exact cache")
            t1_hit = await cache.get_tier1_exact(
                corpus_version=corpus_version,
                lang=effective_lang,
                query=retrieval_query,
                document_ids=document_ids,
                model_scope=model_scope,
            )
            if t1_hit is not None:
                p = t1_hit.payload
                citations = p["citations"]
                if on_citations is not None:
                    await on_citations(citations)
                ttft_ms = (time.perf_counter() - t_start) * 1000.0
                if on_ui_delta is not None:
                    await on_ui_delta(p["openui_text"])
                if tts_queue is not None:
                    for clause in p.get("spoken_clauses", []):
                        await tts_queue.put(clause)
                    await tts_queue.put(None)
                total_ms = (time.perf_counter() - t_start) * 1000.0
                tel = PipelineTelemetry(
                    request_id=req_id,
                    pipeline_mode=mode,
                    detected_lang=target_lang,
                    corpus_version=corpus_version,
                    abstained=bool(p["abstained"]),
                    cache_tier="tier1_exact",
                    retrieval_ms=0.0,
                    rerank_ms=0.0,
                    ttft_ms=round(ttft_ms, 2),
                    ttfa_ms=None,
                    total_ms=round(total_ms, 2),
                    batch_size=1,
                    queue_wait_ms=0.0,
                    tokens_in=0,
                    tokens_out=0,
                    estimated_usd=0.0,
                    provider=str(p.get("provider") or initial_llm.provider_name),
                    model_id=str(p.get("model_id") or initial_llm.model_id),
                    routing_reason=p.get("routing_reason") or initial_route_reason,
                    session_id=session_id,
                    raw_query=nfc_query,
                    rewritten_query=rewritten_out,
                )
                await _log_query(pool, nfc_query, tel)
                if session_id:
                    await persist_turn_pair(
                        pool,
                        session_id=session_id,
                        user_query=nfc_query,
                        assistant_summary=" ".join(p.get("spoken_clauses", []))[:1000],
                        openui_raw=p["openui_text"],
                        citations=citations,
                        telemetry=asdict(tel),
                    )
                return PipelineResult(
                    openui_text=p["openui_text"],
                    spoken_clauses=list(p.get("spoken_clauses", [])),
                    citations=citations,
                    verified_citations=list(p.get("verified_citations", [])),
                    stripped_citations=list(p.get("stripped_citations", [])),
                    telemetry=tel,
                )

        # ------------------------------------------------------------------
        # Query Embedding + Tier 2 Semantic Cache (>= 0.96)
        # ------------------------------------------------------------------
        if on_stage is not None:
            await on_stage("retrieval", "Embedding query & executing hybrid search")

        retrieval_embed_text = condense_long_query_for_retrieval(retrieval_query)
        t_emb_start = time.perf_counter()
        query_vec, embed_batch, embed_wait = await embedder.embed_query_with_stats(
            retrieval_embed_text, use_batcher=(mode == "optimized")
        )
        embed_ms = (time.perf_counter() - t_emb_start) * 1000.0

        if mode == "optimized" and clarification_style is None:
            t2_hit = await cache.get_tier2_semantic(
                corpus_version=corpus_version,
                lang=effective_lang,
                query_embedding=query_vec,
                document_ids=document_ids,
                query_text=retrieval_query,
                model_scope=model_scope,
            )
            if t2_hit is not None:
                p = t2_hit.payload
                citations = p["citations"]
                if on_citations is not None:
                    await on_citations(citations)
                ttft_ms = (time.perf_counter() - t_start) * 1000.0
                if on_ui_delta is not None:
                    await on_ui_delta(p["openui_text"])
                if tts_queue is not None:
                    for clause in p.get("spoken_clauses", []):
                        await tts_queue.put(clause)
                    await tts_queue.put(None)
                total_ms = (time.perf_counter() - t_start) * 1000.0
                tel = PipelineTelemetry(
                    request_id=req_id,
                    pipeline_mode=mode,
                    detected_lang=target_lang,
                    corpus_version=corpus_version,
                    abstained=bool(p["abstained"]),
                    cache_tier="tier2_semantic",
                    retrieval_ms=round(embed_ms, 2),
                    rerank_ms=0.0,
                    ttft_ms=round(ttft_ms, 2),
                    ttfa_ms=None,
                    total_ms=round(total_ms, 2),
                    batch_size=embed_batch,
                    queue_wait_ms=round(embed_wait, 2),
                    tokens_in=0,
                    tokens_out=0,
                    estimated_usd=0.0,
                    provider=str(p.get("provider") or initial_llm.provider_name),
                    model_id=str(p.get("model_id") or initial_llm.model_id),
                    routing_reason=p.get("routing_reason") or initial_route_reason,
                    session_id=session_id,
                    raw_query=nfc_query,
                    rewritten_query=rewritten_out,
                )
                await _log_query(pool, nfc_query, tel)
                if session_id:
                    await persist_turn_pair(
                        pool,
                        session_id=session_id,
                        user_query=nfc_query,
                        assistant_summary=" ".join(p.get("spoken_clauses", []))[:1000],
                        openui_raw=p["openui_text"],
                        citations=citations,
                        telemetry=asdict(tel),
                    )
                return PipelineResult(
                    openui_text=p["openui_text"],
                    spoken_clauses=list(p.get("spoken_clauses", [])),
                    citations=citations,
                    verified_citations=list(p.get("verified_citations", [])),
                    stripped_citations=list(p.get("stripped_citations", [])),
                    telemetry=tel,
                )

        # ------------------------------------------------------------------
        # Hybrid Search (PG17 halfvec + 'simple'/pg_trgm) & Rerank
        # ------------------------------------------------------------------
        retrieval_res = await hybrid_retrieve(
            pool=pool,
            embedder=embedder,
            reranker=reranker,
            query=retrieval_query,
            pipeline_mode=mode,
            document_ids=document_ids,
            precomputed_embedding=query_vec,
            embed_batch_size=embed_batch,
            embed_wait_ms=embed_wait,
        )
        retrieval_ms = embed_ms + retrieval_res.retrieval_ms
        rerank_ms = retrieval_res.rerank_ms
        serialized_citations = _serialize_citations(retrieval_res.chunks)

        if on_citations is not None:
            await on_citations(serialized_citations)

        # ------------------------------------------------------------------
        # Stage 1: Pre-LLM Abstention Gate ($0.00 short-circuit)
        # ------------------------------------------------------------------
        should_gate = (mode == "optimized") or (not retrieval_res.chunks)
        if should_gate and should_abstain_pre_llm(
            retrieval_res.chunks, settings.abstention_threshold
        ):
            if on_stage is not None:
                await on_stage("abstention", "Stage 1 Pre-LLM abstention triggered")
            closest_docs = [c.doc_name for c in retrieval_res.chunks]
            openui_text, tts_msg = build_abstention_openui(target_lang, closest_docs)
            ttft_ms = (time.perf_counter() - t_start) * 1000.0
            if on_ui_delta is not None:
                await on_ui_delta(openui_text)
            if tts_queue is not None:
                await tts_queue.put(tts_msg)
                await tts_queue.put(None)

            spoken_clauses = [tts_msg]
            if mode == "optimized" and clarification_style is None:
                await cache.set_both(
                    corpus_version=corpus_version,
                    lang=effective_lang,
                    query=retrieval_query,
                    query_embedding=query_vec,
                    payload={
                        "openui_text": openui_text,
                        "spoken_clauses": spoken_clauses,
                        "citations": serialized_citations,
                        "verified_citations": [],
                        "stripped_citations": [],
                        "abstained": True,
                        "provider": initial_llm.provider_name,
                        "model_id": initial_llm.model_id,
                        "routing_reason": initial_route_reason,
                    },
                    document_ids=document_ids,
                    model_scope=model_scope,
                )

            total_ms = (time.perf_counter() - t_start) * 1000.0
            tel = PipelineTelemetry(
                request_id=req_id,
                pipeline_mode=mode,
                detected_lang=target_lang,
                corpus_version=corpus_version,
                abstained=True,
                cache_tier=None,
                retrieval_ms=round(retrieval_ms, 2),
                rerank_ms=round(rerank_ms, 2),
                ttft_ms=round(ttft_ms, 2),
                ttfa_ms=None,
                total_ms=round(total_ms, 2),
                batch_size=retrieval_res.batch_size,
                queue_wait_ms=round(retrieval_res.queue_wait_ms, 2),
                tokens_in=0,
                tokens_out=0,
                estimated_usd=0.0,
                provider=initial_llm.provider_name,
                model_id=initial_llm.model_id,
                routing_reason=initial_route_reason,
                session_id=session_id,
                raw_query=nfc_query,
                rewritten_query=rewritten_out,
            )
            await _log_query(pool, nfc_query, tel)
            if session_id:
                await persist_turn_pair(
                    pool,
                    session_id=session_id,
                    user_query=nfc_query,
                    assistant_summary=tts_msg,
                    openui_raw=openui_text,
                    citations=serialized_citations,
                    telemetry=asdict(tel),
                )
            return PipelineResult(
                openui_text=openui_text,
                spoken_clauses=spoken_clauses,
                citations=serialized_citations,
                verified_citations=[],
                stripped_citations=[],
                telemetry=tel,
            )

        # ------------------------------------------------------------------
        # Stage 2: Single-Pass OpenUI Generation + Citation Verification
        # ------------------------------------------------------------------
        context_chars = sum(len(c.content) for c in retrieval_res.chunks)
        active_llm, routing_reason = select_llm_provider(
            model_preference=model_preference,
            default_provider=llm_provider,
            providers=dict(llm_providers or {}),
            query=retrieval_query,
            lang=target_lang,
            context_chars=context_chars,
        )
        span.set_attribute("pramana.llm_provider", active_llm.provider_name)
        span.set_attribute("pramana.llm_routing_reason", routing_reason)

        if on_stage is not None:
            model_short = (
                "Amazon Nova 2 Lite"
                if active_llm.provider_name == "bedrock"
                else "Gemini 3.5 Flash-Lite"
                if active_llm.provider_name == "gemini"
                else active_llm.provider_name
            )
            await on_stage("generation", f"Streaming OpenUI via {model_short}")

        first_token_ms: float | None = None
        user_prompt = build_user_prompt(
            retrieval_query,
            target_lang,
            retrieval_res.chunks,
            clarification_style=clarification_style,
            raw_user_query=nfc_query,
        )
        providers_map = dict(llm_providers or {})
        providers_map.setdefault(llm_provider.provider_name, llm_provider)
        fallback_order = (
            [active_llm]
            + [
                providers_map[name]
                for name in ("bedrock", "gemini")
                if name in providers_map and providers_map[name].provider_name != active_llm.provider_name
            ]
            if (model_preference is None or model_preference == "auto")
            else [active_llm]
        )

        stream_res = None
        for idx_cand, cand_llm in enumerate(fallback_order):
            first_token_ms = None
            emitted_any = False

            async def _forward_delta(delta_txt: str) -> None:
                nonlocal first_token_ms, emitted_any
                if first_token_ms is None:
                    first_token_ms = (time.perf_counter() - t_start) * 1000.0
                if on_ui_delta is not None:
                    emitted_any = True
                    await on_ui_delta(delta_txt)

            processor = OpenUIStreamProcessor(
                chunks=retrieval_res.chunks,
                target_lang=target_lang,
                on_ui_delta=_forward_delta,
                tts_queue=tts_queue,
            )
            try:
                llm_stream = cand_llm.stream_openui(
                    system_prefix=OPENUI_SYSTEM_PROMPT_PREFIX,
                    user_prompt=user_prompt,
                    max_output_tokens=settings.max_output_tokens,
                    token_budget=settings.request_token_budget,
                )
                stream_res = await processor.consume(llm_stream)
                if idx_cand > 0:
                    active_llm = cand_llm
                    routing_reason = f"{routing_reason}_failover_{cand_llm.provider_name}"
                break
            except Exception as exc:
                if emitted_any or idx_cand + 1 >= len(fallback_order):
                    raise
                logger.warning(
                    "auto_llm_provider_failover",
                    failed_provider=cand_llm.provider_name,
                    next_provider=fallback_order[idx_cand + 1].provider_name,
                    error=str(exc),
                )
                if on_stage is not None:
                    next_short = (
                        "Amazon Nova 2 Lite"
                        if fallback_order[idx_cand + 1].provider_name == "bedrock"
                        else "Gemini 3.5 Flash-Lite"
                    )
                    await on_stage("generation", f"Failing over stream to {next_short}")
        assert stream_res is not None

        total_ms = (time.perf_counter() - t_start) * 1000.0
        ttft_ms = first_token_ms if first_token_ms is not None else total_ms
        cost_usd = compute_cost_usd(
            active_llm.model_id, stream_res.tokens_in, stream_res.tokens_out
        )

        if mode == "optimized" and clarification_style is None:
            await cache.set_both(
                corpus_version=corpus_version,
                lang=effective_lang,
                query=retrieval_query,
                query_embedding=query_vec,
                payload={
                    "openui_text": stream_res.openui_text,
                    "spoken_clauses": stream_res.spoken_clauses,
                    "citations": serialized_citations,
                    "verified_citations": stream_res.verified_citations,
                    "stripped_citations": stream_res.stripped_citations,
                    "abstained": stream_res.abstained,
                    "provider": active_llm.provider_name,
                    "model_id": active_llm.model_id,
                    "routing_reason": routing_reason,
                },
                document_ids=document_ids,
                model_scope=model_scope,
            )

        tel = PipelineTelemetry(
            request_id=req_id,
            pipeline_mode=mode,
            detected_lang=target_lang,
            corpus_version=corpus_version,
            abstained=stream_res.abstained,
            cache_tier=None,
            retrieval_ms=round(retrieval_ms, 2),
            rerank_ms=round(rerank_ms, 2),
            ttft_ms=round(ttft_ms, 2),
            ttfa_ms=None,
            total_ms=round(total_ms, 2),
            batch_size=retrieval_res.batch_size,
            queue_wait_ms=round(retrieval_res.queue_wait_ms, 2),
            tokens_in=stream_res.tokens_in,
            tokens_out=stream_res.tokens_out,
            estimated_usd=cost_usd,
            provider=active_llm.provider_name,
            model_id=active_llm.model_id,
            routing_reason=routing_reason,
            session_id=session_id,
            raw_query=nfc_query,
            rewritten_query=rewritten_out,
        )
        await _log_query(pool, nfc_query, tel)
        if session_id:
            await persist_turn_pair(
                pool,
                session_id=session_id,
                user_query=nfc_query,
                assistant_summary=" ".join(stream_res.spoken_clauses)[:1000]
                or stream_res.openui_text[:1000],
                openui_raw=stream_res.openui_text,
                citations=serialized_citations,
                telemetry=asdict(tel),
            )
        return PipelineResult(
            openui_text=stream_res.openui_text,
            spoken_clauses=stream_res.spoken_clauses,
            citations=serialized_citations,
            verified_citations=stream_res.verified_citations,
            stripped_citations=stream_res.stripped_citations,
            telemetry=tel,
        )
