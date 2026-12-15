"""Application settings and strict LLM provider credential resolution."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

import boto3
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded strictly from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Storage (strictly required from environment — zero hardcoded secrets in code)
    database_url: str = Field(..., alias="DATABASE_URL")
    redis_url: str = Field(..., alias="REDIS_URL")

    # LLM Gateway
    llm_provider: Literal["auto", "bedrock", "gemini", "mock"] = Field(
        default="auto", alias="LLM_PROVIDER"
    )
    aws_region: str = Field(default="us-east-1", alias="AWS_REGION")
    bedrock_model_id: str = Field(
        default="us.amazon.nova-2-lite-v1:0", alias="BEDROCK_MODEL_ID"
    )
    bedrock_fast_model_id: str = Field(
        default="us.amazon.nova-micro-v1:0", alias="BEDROCK_FAST_MODEL_ID"
    )
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-3.5-flash-lite", alias="GEMINI_MODEL")
    gemini_judge_model: str = Field(
        default="gemini-4-hydrogen", alias="GEMINI_JUDGE_MODEL"
    )

    # Retrieval & Reranking
    embedding_model: str = Field(
        default="intfloat/multilingual-e5-small", alias="EMBEDDING_MODEL"
    )
    embedding_dim: int = Field(default=384, alias="EMBEDDING_DIM")
    rerank_model: str = Field(
        default="jinaai/jina-reranker-v2-base-multilingual", alias="RERANK_MODEL"
    )
    fastembed_cache_path: str = Field(
        default="/app/.cache/fastembed", alias="FASTEMBED_CACHE_PATH"
    )

    # Pipeline Optimization & Hallucination Gate
    pipeline_mode: Literal["optimized", "baseline"] = Field(
        default="optimized", alias="PIPELINE_MODE"
    )
    embed_max_batch_size: int = Field(default=16, alias="EMBED_MAX_BATCH_SIZE")
    rerank_max_batch_size: int = Field(default=64, alias="RERANK_MAX_BATCH_SIZE")
    max_wait_ms: int = Field(default=15, alias="MAX_WAIT_MS")
    abstention_threshold: float = Field(default=0.45, alias="ABSTENTION_THRESHOLD")
    semantic_cache_threshold: float = Field(
        default=0.98, alias="SEMANTIC_CACHE_THRESHOLD"
    )
    max_output_tokens: int = Field(default=4096, alias="MAX_OUTPUT_TOKENS")
    request_token_budget: int = Field(default=32000, alias="REQUEST_TOKEN_BUDGET")

    # Voice (STT / TTS)
    stt_provider: Literal["auto", "faster_whisper", "gemini"] = Field(
        default="auto", alias="STT_PROVIDER"
    )
    whisper_model: str = Field(default="small", alias="WHISPER_MODEL")
    whisper_compute_type: str = Field(default="int8", alias="WHISPER_COMPUTE_TYPE")
    preload_stt: bool = Field(default=False, alias="PRELOAD_STT")
    gemini_stt_model: str = Field(
        default="gemini-3.5-flash-lite", alias="GEMINI_STT_MODEL"
    )
    tts_provider: Literal["edge", "gemini", "mock"] = Field(
        default="edge", alias="TTS_PROVIDER"
    )

    # Corpus Seeding
    auto_seed_corpus: bool = Field(default=True, alias="AUTO_SEED_CORPUS")
    seed_corpus_dir: str = Field(default="/app/data/corpus", alias="SEED_CORPUS_DIR")

    # Rate Limiting & Internal Benchmark Bypass
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    benchmark_bypass_token: str = Field(default="", alias="BENCHMARK_BYPASS_TOKEN")

    # Observability
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    otel_service_name: str = Field(
        default="pramana-backend", alias="OTEL_SERVICE_NAME"
    )


def has_aws_credentials() -> bool:
    """Detect whether standard AWS IAM / env / profile credentials are available."""
    # Bound IMDS timeout when running off-AWS so local startup stays sub-second.
    os.environ.setdefault("AWS_METADATA_SERVICE_TIMEOUT", "1")
    os.environ.setdefault("AWS_METADATA_SERVICE_NUM_ATTEMPTS", "1")

    if any(
        os.environ.get(var)
        for var in (
            "AWS_ACCESS_KEY_ID",
            "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
            "AWS_CONTAINER_CREDENTIALS_FULL_URI",
            "AWS_WEB_IDENTITY_TOKEN_FILE",
            "AWS_PROFILE",
        )
    ):
        try:
            return boto3.Session().get_credentials() is not None
        except Exception:
            return False

    try:
        creds = boto3.Session().get_credentials()
        return creds is not None and bool(creds.access_key)
    except Exception:
        return False


def resolve_llm_provider(settings: Settings) -> Literal["bedrock", "gemini", "mock"]:
    """Resolve active LLM provider with fail-fast validation on explicit overrides.

    - auto: bedrock (when AWS creds/IAM present) -> gemini (when GEMINI_API_KEY set) -> mock
    - explicit bedrock / gemini: fail fast on startup if required credentials are absent
    """
    mode = settings.llm_provider
    if mode == "mock":
        return "mock"

    if mode == "bedrock":
        if not has_aws_credentials():
            raise RuntimeError(
                "LLM_PROVIDER=bedrock was explicitly set, but no AWS credentials or IAM role were found."
            )
        return "bedrock"

    if mode == "gemini":
        if not settings.gemini_api_key.strip():
            raise RuntimeError(
                "LLM_PROVIDER=gemini was explicitly set, but GEMINI_API_KEY is empty."
            )
        return "gemini"

    # auto mode
    if has_aws_credentials():
        return "bedrock"
    if settings.gemini_api_key.strip():
        return "gemini"
    return "mock"


def resolve_stt_provider(settings: Settings) -> Literal["faster_whisper", "gemini"]:
    """Resolve active STT provider: prefer zero-RAM Gemini STT when GEMINI_API_KEY is set."""
    if settings.stt_provider == "gemini":
        if not settings.gemini_api_key.strip():
            raise RuntimeError(
                "STT_PROVIDER=gemini was explicitly set, but GEMINI_API_KEY is empty."
            )
        return "gemini"
    if settings.stt_provider == "faster_whisper":
        return "faster_whisper"
    if settings.gemini_api_key.strip():
        return "gemini"
    return "faster_whisper"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime Settings instance."""
    return Settings()
