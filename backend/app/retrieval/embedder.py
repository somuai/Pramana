"""FastEmbed ONNX CPU embedding service with AsyncDynamicBatcher support."""

from __future__ import annotations

import asyncio
import unicodedata
from typing import Iterable

import numpy as np
import structlog
from fastembed import TextEmbedding
from fastembed.common.model_description import ModelSource, PoolingType

from app.core.batcher import AsyncDynamicBatcher

logger = structlog.get_logger(__name__)


def _ensure_e5_registered(model_name: str, expected_dim: int) -> None:
    """Register intfloat/multilingual-e5-small if not built into FastEmbed registry."""
    supported = {m["model"].lower() for m in TextEmbedding.list_supported_models()}
    if model_name.lower() not in supported:
        TextEmbedding.add_custom_model(
            model=model_name,
            pooling=PoolingType.MEAN,
            normalization=True,
            sources=ModelSource(hf=model_name),
            dim=expected_dim,
            model_file="onnx/model.onnx",
        )


def _format_prefixed(texts: Iterable[str], prefix: str) -> list[str]:
    formatted: list[str] = []
    for text in texts:
        stripped = unicodedata.normalize("NFC", text).strip()
        if stripped.startswith(prefix):
            formatted.append(stripped)
        else:
            formatted.append(f"{prefix}{stripped}")
    return formatted


class EmbedderService:
    """ONNX CPU embedder enforcing E5 prefixes and micro-batched query inference."""

    def __init__(
        self,
        model_name: str = "intfloat/multilingual-e5-small",
        expected_dim: int = 384,
        cache_dir: str = "/app/.cache/fastembed",
        max_batch_size: int = 16,
        max_wait_ms: int = 15,
    ) -> None:
        self.model_name = model_name
        self.expected_dim = expected_dim
        self.cache_dir = cache_dir

        _ensure_e5_registered(model_name, expected_dim)
        self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)

        probe = list(self._model.embed(["query: dimension verification"]))
        if not probe or len(probe[0]) != expected_dim:
            actual = len(probe[0]) if probe else None
            raise RuntimeError(
                f"Embedder dimension mismatch for {model_name}: expected {expected_dim}, got {actual}"
            )

        self.query_batcher: AsyncDynamicBatcher[str, list[float]] = AsyncDynamicBatcher(
            process_fn=lambda batch: self.embed_sync(batch, is_query=True),
            max_batch_size=max_batch_size,
            max_wait_ms=max_wait_ms,
            name="embed-query-batcher",
        )
        logger.info(
            "embedder_loaded",
            model=model_name,
            dim=expected_dim,
            max_batch_size=max_batch_size,
            max_wait_ms=max_wait_ms,
        )

    def embed_sync(self, texts: list[str], is_query: bool = False) -> list[list[float]]:
        """Synchronous ONNX batch embedding (run off the asyncio event loop)."""
        if not texts:
            return []
        prefix = "query: " if is_query else "passage: "
        prefixed = _format_prefixed(texts, prefix)
        vectors = list(self._model.embed(prefixed))
        result: list[list[float]] = []
        for vec in vectors:
            arr = np.asarray(vec, dtype=np.float32)
            norm = float(np.linalg.norm(arr))
            if norm > 0.0:
                arr = arr / norm
            result.append(arr.tolist())
        return result

    def _embed_batched_sync(
        self, texts: list[str], is_query: bool = False, batch_size: int = 64
    ) -> list[list[float]]:
        """Embed passages in bounded vectorized CPU batches without bloating RAM."""
        if not texts:
            return []
        step = max(1, int(batch_size))
        if len(texts) <= step:
            return self.embed_sync(texts, is_query=is_query)
        all_vecs: list[list[float]] = []
        for idx in range(0, len(texts), step):
            batch = texts[idx : idx + step]
            all_vecs.extend(self.embed_sync(batch, is_query=is_query))
        return all_vecs

    async def embed_passages(
        self, texts: list[str], batch_size: int = 64
    ) -> list[list[float]]:
        """Embed document passages asynchronously in vectorized batches (default 64)."""
        return await asyncio.to_thread(self._embed_batched_sync, texts, False, batch_size)

    async def embed_query(self, query: str) -> list[float]:
        """Embed a single search query through the dynamic micro-batcher."""
        vec, _, _ = await self.embed_query_with_stats(query, use_batcher=True)
        return vec

    async def embed_query_with_stats(
        self, query: str, use_batcher: bool = True
    ) -> tuple[list[float], int, float]:
        """Embed a query returning (vector, batch_size, queue_wait_ms)."""
        if use_batcher:
            outcome = await self.query_batcher.submit(query)
            return outcome.value, outcome.batch_size, outcome.queue_wait_ms
        outcomes = await self.query_batcher.run_unbatched([query])
        return outcomes[0].value, outcomes[0].batch_size, outcomes[0].queue_wait_ms

    async def close(self) -> None:
        """Close the underlying AsyncDynamicBatcher worker."""
        await self.query_batcher.close()
