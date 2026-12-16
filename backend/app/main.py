"""FastAPI application entrypoint and lifespan wiring."""

from __future__ import annotations

from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.chat_http import router as chat_http_router
from app.api.chat_ws import router as chat_ws_router
from app.api.documents import router as documents_router
from app.api.sessions import router as sessions_router
from app.api.voice import router as voice_router
from app.core.cache import TwoTierCache
from app.core.config import get_settings
from app.core.db import (
    check_db_health,
    create_db_pool,
    ensure_session_tables,
    get_corpus_version,
    verify_schema_embedding_dim,
)
from app.core.logging import configure_logging_and_telemetry, instrument_fastapi
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.redis import check_redis_health, create_redis_client
from app.generation.llm_gateway import (
    build_llm_provider,
    build_llm_provider_registry,
)
from app.ingestion.service import auto_seed_if_empty
from app.retrieval.embedder import EmbedderService
from app.retrieval.reranker import RerankerService
from app.voice.stt import STTService
from app.voice.tts import TTSService

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize DB pool, verify schema dim, load ONNX models, cache, and LLM gateway."""
    settings = get_settings()
    configure_logging_and_telemetry(settings.otel_service_name, settings.log_level)

    llm_provider = build_llm_provider(settings)
    llm_providers = build_llm_provider_registry(settings, llm_provider)
    if llm_provider.provider_name == "mock":
        logger.warning(
            "llm_provider_mock_active",
            configured=settings.llm_provider,
            reason="No AWS IAM or GEMINI_API_KEY credentials found; deterministic mock synthesizer active.",
        )
    else:
        logger.info(
            "llm_provider_resolved",
            provider=llm_provider.provider_name,
            model_id=llm_provider.model_id,
        )

    pool = await create_db_pool(settings.database_url)
    await verify_schema_embedding_dim(pool, settings.embedding_dim)
    await ensure_session_tables(pool)
    redis_client = create_redis_client(settings.redis_url)
    await check_redis_health(redis_client)

    embedder = EmbedderService(
        model_name=settings.embedding_model,
        expected_dim=settings.embedding_dim,
        cache_dir=settings.fastembed_cache_path,
        max_batch_size=settings.embed_max_batch_size,
        max_wait_ms=settings.max_wait_ms,
    )
    reranker = RerankerService(
        model_name=settings.rerank_model,
        cache_dir=settings.fastembed_cache_path,
        max_batch_size=settings.rerank_max_batch_size,
        max_wait_ms=settings.max_wait_ms,
    )
    cache = TwoTierCache(
        redis_client=redis_client,
        semantic_threshold=settings.semantic_cache_threshold,
    )
    stt_service = STTService.from_settings(settings)
    tts_service = TTSService.from_settings(settings)
    rate_limiter = SlidingWindowRateLimiter(
        redis_client=redis_client,
        enabled=settings.rate_limit_enabled,
        benchmark_bypass_token=settings.benchmark_bypass_token,
    )

    app.state.settings = settings
    app.state.llm_provider = llm_provider
    app.state.llm_providers = llm_providers
    app.state.active_llm_provider = llm_provider.provider_name
    app.state.db_pool = pool
    app.state.redis = redis_client
    app.state.cache = cache
    app.state.embedder = embedder
    app.state.reranker = reranker
    app.state.stt_service = stt_service
    app.state.tts_service = tts_service
    app.state.rate_limiter = rate_limiter

    if settings.auto_seed_corpus:
        await auto_seed_if_empty(pool, embedder, settings.seed_corpus_dir)

    corpus_version = await get_corpus_version(pool)
    from app.cli import format_banner

    print(
        format_banner(
            subtitle=(
                f"provider={llm_provider.provider_name} ({llm_provider.model_id}) · "
                f"corpus=v{corpus_version} · {settings.embedding_dim}d"
            ),
            color=False,
        ),
        flush=True,
    )

    try:
        yield
    finally:
        await reranker.close()
        await embedder.close()
        await redis_client.aclose()
        await pool.close()


app = FastAPI(
    title="Pramana Enterprise Knowledge Assistant",
    version="0.2.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def sliding_window_rate_limit(request: Request, call_next):
    """Enforce Redis sliding-window rate limits and attach X-RateLimit-* headers."""
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        return await call_next(request)
    decision = await limiter.check_http(request)
    if decision is None:
        return await call_next(request)
    if not decision.allowed:
        return JSONResponse(
            status_code=429,
            content={
                "detail": (
                    f"Rate limit exceeded for '{decision.rule.name}'. "
                    f"Retry after {decision.retry_after}s."
                ),
                "bucket": decision.rule.name,
                "retry_after": decision.retry_after,
            },
            headers=decision.headers(),
        )
    response = await call_next(request)
    for header_name, header_val in decision.headers().items():
        response.headers[header_name] = header_val
    return response


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
instrument_fastapi(app)
app.include_router(documents_router)
app.include_router(sessions_router)
app.include_router(chat_http_router)
app.include_router(voice_router)
app.include_router(chat_ws_router)


@app.get("/health")
@app.get("/api/health")
async def health(request: Request) -> dict:
    """Return service health, active LLM provider, embedding/rerank config, and corpus version."""
    pool = request.app.state.db_pool
    redis_client = request.app.state.redis
    settings = request.app.state.settings
    llm_provider = request.app.state.llm_provider

    llm_providers = getattr(request.app.state, "llm_providers", None) or {
        llm_provider.provider_name: llm_provider
    }

    db_ok = await check_db_health(pool)
    redis_ok = await check_redis_health(redis_client)
    corpus_version = await get_corpus_version(pool)
    async with pool.acquire() as conn:
        doc_count = await conn.fetchval("SELECT COUNT(*) FROM documents")

    return {
        "status": "healthy" if (db_ok and redis_ok) else "degraded",
        "db": db_ok,
        "redis": redis_ok,
        "active_llm_provider": llm_provider.provider_name,
        "active_llm_model": llm_provider.model_id,
        "available_llm_providers": [
            p for p in ("bedrock", "gemini", "mock") if p in llm_providers
        ],
        "embedding_model": settings.embedding_model,
        "embedding_dim": settings.embedding_dim,
        "rerank_model": settings.rerank_model,
        "corpus_version": corpus_version,
        "document_count": int(doc_count or 0),
        "stt_loaded": bool(getattr(request.app.state, "stt_service", None) and request.app.state.stt_service.is_loaded),
    }
