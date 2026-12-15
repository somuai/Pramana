"""FastEmbed ONNX multilingual cross-encoder reranker with AsyncDynamicBatcher."""

from __future__ import annotations

import math
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import structlog
from fastembed.rerank.cross_encoder import TextCrossEncoder

from app.core.batcher import AsyncDynamicBatcher

logger = structlog.get_logger(__name__)


def sigmoid_score(raw_logit: float) -> float:
    """Map raw cross-encoder logit smoothly to calibrated (0.0, 1.0) score."""
    clamped = max(-30.0, min(30.0, float(raw_logit)))
    return 1.0 / (1.0 + math.exp(-clamped))


class RerankerService:
    """Multilingual ONNX cross-encoder reranker coalescing concurrent requests."""

    def __init__(
        self,
        model_name: str = "jinaai/jina-reranker-v2-base-multilingual",
        cache_dir: str = "/app/.cache/fastembed",
        max_batch_size: int = 64,
        max_wait_ms: int = 15,
    ) -> None:
        self.model_name = model_name
        self.cache_dir = cache_dir
        self._model = TextCrossEncoder(
            model_name=model_name, cache_dir=cache_dir, threads=1
        )
        self._sub_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="rerank-sub")

        self.pair_batcher: AsyncDynamicBatcher[tuple[str, str], float] = (
            AsyncDynamicBatcher(
                process_fn=self._rerank_pairs_sync,
                max_batch_size=max_batch_size,
                max_wait_ms=max_wait_ms,
                max_concurrent_batches=4,
                name="rerank-pair-batcher",
            )
        )
        logger.info(
            "reranker_loaded",
            model=model_name,
            max_batch_size=max_batch_size,
            max_wait_ms=max_wait_ms,
        )

    def _score_chunk(self, chunk: list[tuple[str, str]]) -> list[float]:
        # batch_size=1 prevents long Indic/English chunks from padding shorter pairs in mixed groups
        raw_scores = list(self._model.rerank_pairs(chunk, batch_size=1))
        return [sigmoid_score(score) for score in raw_scores]

    def _rerank_pairs_sync(self, pairs: list[tuple[str, str]]) -> list[float]:
        """Run deduplicated cross-encoder scoring on (query, passage) pairs off-loop."""
        if not pairs:
            return []
        normalized_pairs = [
            (
                unicodedata.normalize("NFC", q),
                unicodedata.normalize("NFC", doc),
            )
            for q, doc in pairs
        ]
        # Deduplicate identical (query, doc) pairs within coalesced batches
        unique_pairs: list[tuple[str, str]] = []
        index_by_pair: dict[tuple[str, str], int] = {}
        inverse_indices: list[int] = []
        for pair in normalized_pairs:
            idx = index_by_pair.get(pair)
            if idx is None:
                idx = len(unique_pairs)
                index_by_pair[pair] = idx
                unique_pairs.append(pair)
            inverse_indices.append(idx)

        if len(unique_pairs) <= 4:
            unique_scores = self._score_chunk(unique_pairs)
        else:
            sub_size = max(2, math.ceil(len(unique_pairs) / 8))
            slices = [
                unique_pairs[i : i + sub_size]
                for i in range(0, len(unique_pairs), sub_size)
            ]
            futures = [self._sub_pool.submit(self._score_chunk, slc) for slc in slices]
            unique_scores = []
            for fut in futures:
                unique_scores.extend(fut.result())

        return [unique_scores[idx] for idx in inverse_indices]

    async def score_with_stats(
        self,
        query: str,
        documents: list[str],
        use_batcher: bool = True,
    ) -> tuple[list[float], int, float]:
        """Score documents against query, returning (scores, batch_size, queue_wait_ms)."""
        if not documents:
            return [], 1, 0.0

        pairs = [(query, doc) for doc in documents]
        if use_batcher:
            outcomes = await self.pair_batcher.submit_many(pairs)
        else:
            outcomes = await self.pair_batcher.run_unbatched(pairs)

        scores = [o.value for o in outcomes]
        max_batch = max(o.batch_size for o in outcomes)
        max_wait = max(o.queue_wait_ms for o in outcomes)
        return scores, max_batch, max_wait

    async def close(self) -> None:
        """Close the reranker batcher worker and thread pool."""
        await self.pair_batcher.close()
        self._sub_pool.shutdown(wait=False)
