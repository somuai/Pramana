"""Hybrid multilingual retrieval: PG17 halfvec HNSW + 'simple' FTS + pg_trgm + RRF + rerank."""

from __future__ import annotations

import asyncio
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from typing import Literal

import asyncpg
import structlog
from pgvector import HalfVector

from app.retrieval.embedder import EmbedderService
from app.retrieval.reranker import RerankerService

logger = structlog.get_logger(__name__)

_RRF_K = 60

# Matches exact enterprise codes/identifiers like AC-2(1), SC-7(4), FND05-BP04, Tier-0, ISO-27001
_CODE_NEEDLE_RE = re.compile(
    r"\b[A-Za-z]{1,10}\d*[-\u2010\u2013][A-Za-z0-9]{1,10}(?:\(\d+\))?(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9_])"
    r"|\b[A-Za-z]{2,8}-\d+(?:\(\d+\))?(?![A-Za-z0-9_])"
)
_QUOTED_NEEDLE_RE = re.compile(r'"([^"]{2,64})"')


def extract_needle_tokens(query: str) -> list[str]:
    """Detect exact policy/control codes or quoted needles for lexical boosting."""
    nfc = unicodedata.normalize("NFC", query)
    needles: list[str] = []
    seen: set[str] = set()
    for match in _CODE_NEEDLE_RE.findall(nfc):
        clean = match.strip()
        low = clean.lower()
        if clean and low not in seen:
            seen.add(low)
            needles.append(clean)
    for match in _QUOTED_NEEDLE_RE.findall(nfc):
        clean = match.strip()
        low = clean.lower()
        if clean and low not in seen:
            seen.add(low)
            needles.append(clean)
    return needles[:8]


@dataclass(slots=True)
class RetrievedChunk:
    """Retrieved chunk with full dense, lexical, RRF, and cross-encoder telemetry."""

    chunk_id: str
    document_id: str
    doc_name: str
    page_number: int
    section_title: str
    chunk_index: int
    content: str
    contextual_content: str
    dense_rank: int | None
    lexical_rank: int | None
    rrf_score: float
    rerank_score: float
    sibling_context: str | None = None


@dataclass(slots=True)
class RetrievalResult:
    """Output of hybrid retrieval including latency and micro-batch stats."""

    chunks: list[RetrievedChunk]
    query_embedding: list[float]
    retrieval_ms: float
    rerank_ms: float
    batch_size: int
    queue_wait_ms: float


async def _dense_search(
    pool: asyncpg.Pool,
    query_vec: list[float],
    language: str | None = None,
    document_ids: list[str] | None = None,
    limit: int = 25,
) -> list[dict]:
    """Execute halfvec(384) HNSW search; uses iterative_scan inside transaction when filtered."""
    vec = HalfVector(query_vec)
    doc_uuids = [uuid.UUID(d) for d in document_ids] if document_ids else None
    is_filtered = bool(language or doc_uuids)

    async with pool.acquire() as conn:
        async with conn.transaction():
            if is_filtered:
                await conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order;")

            rows = await conn.fetch(
                """
                SELECT c.id, c.document_id, c.doc_name, c.page_number,
                       c.section_title, c.chunk_index, c.content, c.contextual_content,
                       1.0 - (c.embedding <=> $1::halfvec(384)) AS dense_sim
                FROM chunks c
                WHERE ($2::text IS NULL OR EXISTS (
                    SELECT 1 FROM documents d WHERE d.id = c.document_id AND d.language = $2
                ))
                  AND ($3::uuid[] IS NULL OR c.document_id = ANY($3))
                ORDER BY c.embedding <=> $1::halfvec(384)
                LIMIT $4
                """,
                vec,
                language,
                doc_uuids,
                limit,
            )
    return [dict(r) for r in rows]


async def _lexical_search(
    pool: asyncpg.Pool,
    normalized_query: str,
    language: str | None = None,
    document_ids: list[str] | None = None,
    limit: int = 25,
    needle_tokens: list[str] | None = None,
) -> list[dict]:
    """Execute multilingual 'simple' FTS + pg_trgm trigram search + needle ILIKE boosting."""
    doc_uuids = [uuid.UUID(d) for d in document_ids] if document_ids else None
    clean_q = unicodedata.normalize("NFC", normalized_query).strip()
    if not clean_q:
        return []

    needles = needle_tokens if needle_tokens is not None else extract_needle_tokens(clean_q)
    ilike_patterns = [f"%{n}%" for n in needles]

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL pg_trgm.word_similarity_threshold = 0.25;")
            rows = await conn.fetch(
                """
                WITH q AS (
                    SELECT plainto_tsquery('simple', $1) AS tsq_plain,
                           websearch_to_tsquery('simple', $1) AS tsq_web,
                           $1::text AS raw_q,
                           $5::text[] AS needle_patterns
                )
                SELECT c.id, c.document_id, c.doc_name, c.page_number,
                       c.section_title, c.chunk_index, c.content, c.contextual_content,
                       (
                           GREATEST(
                               ts_rank_cd(c.tsv, q.tsq_plain),
                               ts_rank_cd(c.tsv, q.tsq_web)
                           ) * 2.0
                           + GREATEST(
                               word_similarity(q.raw_q, c.content),
                               word_similarity(q.raw_q, coalesce(c.section_title, ''))
                           )
                           + CASE
                               WHEN cardinality(q.needle_patterns) > 0 AND (
                                   c.content ILIKE ANY(q.needle_patterns)
                                   OR coalesce(c.section_title, '') ILIKE ANY(q.needle_patterns)
                               )
                               THEN 3.5
                               ELSE 0.0
                           END
                       ) AS lexical_score
                FROM chunks c
                CROSS JOIN q
                WHERE (
                    c.tsv @@ q.tsq_plain
                    OR c.tsv @@ q.tsq_web
                    OR q.raw_q <% c.content
                    OR c.content % q.raw_q
                    OR (cardinality(q.needle_patterns) > 0 AND (
                        c.content ILIKE ANY(q.needle_patterns)
                        OR coalesce(c.section_title, '') ILIKE ANY(q.needle_patterns)
                    ))
                )
                  AND ($2::text IS NULL OR EXISTS (
                      SELECT 1 FROM documents d WHERE d.id = c.document_id AND d.language = $2
                  ))
                  AND ($3::uuid[] IS NULL OR c.document_id = ANY($3))
                ORDER BY lexical_score DESC
                LIMIT $4
                """,
                clean_q,
                language,
                doc_uuids,
                limit,
                ilike_patterns,
            )
    return [dict(r) for r in rows]


def reciprocal_rank_fusion(
    dense_rows: list[dict],
    lexical_rows: list[dict],
    k: int = _RRF_K,
    top_n: int = 20,
    lexical_weight: float = 1.0,
) -> list[RetrievedChunk]:
    """Fuse dense and lexical results via RRF with optional lexical needle boost."""
    merged: dict[str, dict] = {}

    for rank, row in enumerate(dense_rows, start=1):
        cid = str(row["id"])
        entry = merged.setdefault(
            cid,
            {
                "row": row,
                "dense_rank": None,
                "lexical_rank": None,
                "rrf_score": 0.0,
            },
        )
        entry["dense_rank"] = rank
        entry["rrf_score"] += 1.0 / (k + rank)

    for rank, row in enumerate(lexical_rows, start=1):
        cid = str(row["id"])
        entry = merged.setdefault(
            cid,
            {
                "row": row,
                "dense_rank": None,
                "lexical_rank": None,
                "rrf_score": 0.0,
            },
        )
        entry["lexical_rank"] = rank
        entry["rrf_score"] += float(lexical_weight) / (k + rank)

    ranked = sorted(
        merged.values(),
        key=lambda item: (
            -item["rrf_score"],
            item["dense_rank"] if item["dense_rank"] is not None else 999,
            item["lexical_rank"] if item["lexical_rank"] is not None else 999,
        ),
    )[:top_n]

    chunks: list[RetrievedChunk] = []
    for item in ranked:
        r = item["row"]
        chunks.append(
            RetrievedChunk(
                chunk_id=str(r["id"]),
                document_id=str(r["document_id"]),
                doc_name=r["doc_name"],
                page_number=int(r["page_number"]),
                section_title=r["section_title"] or "Overview",
                chunk_index=int(r["chunk_index"]),
                content=r["content"],
                contextual_content=r["contextual_content"],
                dense_rank=item["dense_rank"],
                lexical_rank=item["lexical_rank"],
                rrf_score=float(item["rrf_score"]),
                rerank_score=0.0,
            )
        )
    return chunks


async def attach_sibling_context(
    pool: asyncpg.Pool,
    top_chunks: list[RetrievedChunk],
) -> None:
    """Small-to-big context expansion: attach adjacent chunk_index +/- 1 from same (doc, page)."""
    if not top_chunks:
        return

    doc_ids = list({uuid.UUID(c.document_id) for c in top_chunks})
    pages = list({c.page_number for c in top_chunks})
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT document_id, page_number, chunk_index, content
            FROM chunks
            WHERE document_id = ANY($1)
              AND page_number = ANY($2)
            ORDER BY document_id, page_number, chunk_index
            """,
            doc_ids,
            pages,
        )

    lookup: dict[tuple[str, int, int], str] = {
        (str(r["document_id"]), int(r["page_number"]), int(r["chunk_index"])): str(r["content"])
        for r in rows
    }
    for chunk in top_chunks:
        neighbors: list[str] = []
        prev_txt = lookup.get((chunk.document_id, chunk.page_number, chunk.chunk_index - 1))
        next_txt = lookup.get((chunk.document_id, chunk.page_number, chunk.chunk_index + 1))
        if prev_txt:
            neighbors.append(f"[Previous excerpt on p. {chunk.page_number}]\n{prev_txt[:550]}")
        if next_txt:
            neighbors.append(f"[Following excerpt on p. {chunk.page_number}]\n{next_txt[:550]}")
        if neighbors:
            chunk.sibling_context = "\n".join(neighbors)


async def hybrid_retrieve(
    pool: asyncpg.Pool,
    embedder: EmbedderService,
    reranker: RerankerService,
    query: str,
    pipeline_mode: Literal["optimized", "baseline"] = "optimized",
    language_filter: str | None = None,
    document_ids: list[str] | None = None,
    precomputed_embedding: list[float] | None = None,
    embed_batch_size: int = 1,
    embed_wait_ms: float = 0.0,
) -> RetrievalResult:
    """Execute hybrid retrieval + needle-aware RRF + cross-encoder reranking + sibling expansion."""
    nfc_query = unicodedata.normalize("NFC", query).strip()
    use_batcher = pipeline_mode == "optimized"
    needles = extract_needle_tokens(nfc_query)
    lexical_weight = 1.6 if needles else 1.0

    t_ret_start = time.perf_counter()
    if precomputed_embedding is None:
        query_vec, e_batch, e_wait = await embedder.embed_query_with_stats(
            nfc_query, use_batcher=use_batcher
        )
    else:
        query_vec, e_batch, e_wait = precomputed_embedding, embed_batch_size, embed_wait_ms

    if pipeline_mode == "optimized":
        dense_rows, lexical_rows = await asyncio.gather(
            _dense_search(pool, query_vec, language=language_filter, document_ids=document_ids, limit=25),
            _lexical_search(
                pool,
                nfc_query,
                language=language_filter,
                document_ids=document_ids,
                limit=25,
                needle_tokens=needles,
            ),
        )
    else:
        dense_rows = await _dense_search(
            pool, query_vec, language=language_filter, document_ids=document_ids, limit=25
        )
        lexical_rows = await _lexical_search(
            pool,
            nfc_query,
            language=language_filter,
            document_ids=document_ids,
            limit=25,
            needle_tokens=needles,
        )

    # Baseline reranks exhaustive top-20 unbatched; optimized prunes weak RRF tail before batched cross-encoder
    rerank_cap = 10 if pipeline_mode == "optimized" else 20
    fused = reciprocal_rank_fusion(
        dense_rows,
        lexical_rows,
        k=_RRF_K,
        top_n=rerank_cap,
        lexical_weight=lexical_weight,
    )
    t_ret_end = time.perf_counter()
    retrieval_ms = (t_ret_end - t_ret_start) * 1000.0

    t_rerank_start = time.perf_counter()
    if fused:
        scores, r_batch, r_wait = await reranker.score_with_stats(
            nfc_query,
            [c.contextual_content for c in fused],
            use_batcher=use_batcher,
        )
        for chunk, score in zip(fused, scores, strict=True):
            chunk.rerank_score = float(score)
        fused.sort(key=lambda c: (-c.rerank_score, -c.rrf_score))
        top5 = fused[:5]
        if pipeline_mode == "optimized":
            await attach_sibling_context(pool, top5)
    else:
        r_batch, r_wait = 1, 0.0
        top5 = []

    rerank_ms = (time.perf_counter() - t_rerank_start) * 1000.0
    effective_batch = max(e_batch, r_batch) if use_batcher else 1
    effective_wait = max(e_wait, r_wait) if use_batcher else 0.0

    return RetrievalResult(
        chunks=top5,
        query_embedding=query_vec,
        retrieval_ms=retrieval_ms,
        rerank_ms=rerank_ms,
        batch_size=effective_batch,
        queue_wait_ms=effective_wait,
    )
