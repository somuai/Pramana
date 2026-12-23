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
_ENHANCEMENT_CODE_RE = re.compile(r"^([A-Za-z]{2,8}-\d+)\((\d+)\)$")
_ERRATA_DATE_RE = re.compile(
    r"\b\d{2}-\d{2}-\d{4}\s+(?:Substantive|Editorial)\b", re.IGNORECASE
)
_WITHDRAWN_MOVED_RE = re.compile(
    r"\[Withdrawn:\s*(?:Moved to|Incorporated into)\s+[A-Za-z0-9()\-]+", re.IGNORECASE
)
_MAPPING_STUB_RE = re.compile(r"\bW:\s*(?:Moved to|Incorporated into)\b", re.IGNORECASE)

_UI_PREFIX_PHRASES_RE = re.compile(
    r"^\s*(?:build|create|generate|make|show|give\s+me|present|prepare)\s+"
    r"(?:an?\s+|the\s+)?(?:executive\s+|interactive\s+|structured\s+|detailed\s+|comprehensive\s+)?"
    r"(?:breakdown|dashboard|summary|overview|report|table|chart|comparison|visualization|view)\s+"
    r"(?:of|for|about|on|comparing)\s+(?:our\s+|the\s+)?",
    re.IGNORECASE,
)
_UI_FORMAT_CLAUSES_RE = re.compile(
    r"\b(?:in\s+(?:an?\s+)?(?:structured|interactive|executive|tabular|visual)\s+"
    r"(?:compliance\s+|dashboard\s+|comparison\s+)?(?:view|layout|dashboard|format|report)"
    r"(?:\s+with\s+(?:tabs?|charts?|cards?|tables?|filters?|sections?|accordions?)\s*(?:for\s+)?)?"
    r"|with\s+(?:interactive\s+)?(?:tabs?|charts?|cards?|kpi\s+cards?|tables?|filters?|follow[- ]?ups?)\s+(?:for\s+)?)\b",
    re.IGNORECASE,
)
_RETRIEVAL_STOPWORDS = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "and", "or", "is", "are",
    "was", "were", "be", "been", "with", "by", "from", "as", "into", "about", "our",
    "all", "your", "my", "their", "its", "this", "that", "these", "those", "what",
    "which", "who", "whom", "how", "where", "when", "why", "do", "does", "did", "can",
    "could", "should", "would", "across", "both", "compare", "versus", "vs", "key",
    "requirements", "differences", "view", "tabs", "dashboard", "breakdown",
    "ka", "ke", "ki", "ko", "me", "mein", "se", "hai", "hain", "ho", "aur", "kya",
    "এবং", "ও", "এর", "কী", "কি", "করে", "হয়",
})


def condense_long_query_for_retrieval(query: str, max_chars: int = 1200) -> str:
    """Keep trailing question + extracted policy codes + lead excerpt within E5's 512-token limit.

    Prevents intfloat/multilingual-e5-small from silently truncating the actual question when a user
    pastes a 400-800 word email or contract clause followed by 'Does this violate our policy?'.
    """
    nfc = unicodedata.normalize("NFC", query or "").strip()
    if len(nfc) <= max_chars:
        return nfc

    needles = extract_needle_tokens(nfc)
    needle_str = (" " + " ".join(needles[:8])) if needles else ""
    tail = nfc[-440:].strip()
    lead_budget = max(200, max_chars - len(tail) - len(needle_str) - 12)
    lead = nfc[:lead_budget].strip()
    return f"{tail}{needle_str}\n{lead}".strip()


def strip_ui_phrasing_for_retrieval(query: str) -> str:
    """Strip presentation/layout boilerplate (charts, tabs, executive view) before retrieval/rerank."""
    nfc = unicodedata.normalize("NFC", query).strip()
    stripped = _UI_PREFIX_PHRASES_RE.sub("", nfc)
    stripped = _UI_FORMAT_CLAUSES_RE.sub(" ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip(" ,.;:-")
    # Guard: only adopt stripped form if >= 3 substantive content chars/tokens remain
    words = re.findall(r"[\w\u0900-\u097F\u0980-\u09FF]{2,}", stripped)
    chosen = stripped if len(words) >= 3 else nfc
    return condense_long_query_for_retrieval(chosen)


def build_or_tsquery_expr(query: str) -> str:
    """Build safe PostgreSQL 'simple' OR tsquery string for multi-term lexical overlap."""
    nfc = unicodedata.normalize("NFC", query).lower()
    tokens = re.findall(r"[\w\u0900-\u097F\u0980-\u09FF]+", nfc)
    selected: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if len(tok) < 2 or tok in _RETRIEVAL_STOPWORDS or tok in seen:
            continue
        if not re.fullmatch(r"[\w\u0900-\u097F\u0980-\u09FF]+", tok):
            continue
        seen.add(tok)
        selected.append(tok)
        if len(selected) >= 14:
            break
    return " | ".join(selected)


def parse_enhancement_needles(needles: list[str]) -> list[tuple[str, str, str]]:
    """Return list of (full_code, base_code, enh_num) for control enhancement codes like SC-7(5)."""
    parsed: list[tuple[str, str, str]] = []
    for needle in needles:
        m = _ENHANCEMENT_CODE_RE.match(needle.strip())
        if m:
            parsed.append((needle.strip(), m.group(1).upper(), m.group(2)))
    return parsed


def compute_stub_quality_multiplier(content: str, section_title: str = "") -> float:
    """Downrank withdrawn redirect stubs, errata change-logs, and sparse back-of-book index rows."""
    stripped = (content or "").strip()
    if len(stripped) < 45:
        return 0.50
    if len(stripped) < 140:
        # Keep genuine concise policy sentences while still penalizing sparse index/TOC stubs.
        prose_words = re.findall(r"\b[a-z\u0900-\u097F\u0980-\u09FF]{3,}\b", stripped)
        has_sentence_prose = len(prose_words) >= 6 and bool(re.search(r"[.!?।]$", stripped))
        if not has_sentence_prose:
            return 0.50

    has_errata = len(_ERRATA_DATE_RE.findall(stripped)) >= 1
    if has_errata:
        return 0.60

    if _WITHDRAWN_MOVED_RE.search(stripped) and len(stripped) < 600:
        return 0.55

    if len(_MAPPING_STUB_RE.findall(stripped)) >= 2:
        return 0.60

    return 1.0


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
) -> tuple[list[dict], dict[str, set[str]]]:
    """Execute multilingual 'simple' FTS + pg_trgm trigram search + owning-family enhancement matching."""
    doc_uuids = [uuid.UUID(d) for d in document_ids] if document_ids else None
    clean_q = unicodedata.normalize("NFC", normalized_query).strip()
    if not clean_q:
        return [], {}

    needles = needle_tokens if needle_tokens is not None else extract_needle_tokens(clean_q)
    ilike_patterns = [f"%{n}%" for n in needles]
    enhancements = parse_enhancement_needles(needles)
    enh_bases = list({base for _, base, _ in enhancements})
    enh_sub_patterns = list({f"%({sub}) %" for _, _, sub in enhancements})

    family_map: dict[str, set[str]] = {}

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL pg_trgm.word_similarity_threshold = 0.25;")

            if enh_bases:
                anchor_regex = (
                    r"(?:incorporated\s+into\s+("
                    + "|".join(re.escape(b) for b in enh_bases)
                    + r")\M|^[SO]\s+("
                    + "|".join(re.escape(b) for b in enh_bases)
                    + r")\(\d+\)|^("
                    + "|".join(re.escape(b) for b in enh_bases)
                    + r")\s+[A-Z])"
                )
                fam_rows = await conn.fetch(
                    """
                    SELECT DISTINCT
                        trim(regexp_replace(
                            regexp_replace(coalesce(section_title, ''), '^\\(\\d+\\)\\s*', ''),
                            '\\s*\\|.*$', ''
                        )) AS family_title
                    FROM chunks
                    WHERE ($1::uuid[] IS NULL OR document_id = ANY($1))
                      AND trim(content) ~* $2
                      AND length(coalesce(section_title, '')) BETWEEN 4 AND 80
                      AND coalesce(section_title, '') !~ '^(PAGE|WITHDRAWN|\\d)'
                    """,
                    doc_uuids,
                    anchor_regex,
                )
                fam_titles = [
                    r["family_title"].strip()
                    for r in fam_rows
                    if re.match(r"^[A-Za-z][A-Za-z \-]{3,}$", (r["family_title"] or "").strip())
                ]
                for full_code, _, sub in enhancements:
                    pats = family_map.setdefault(full_code.lower(), set())
                    for ft in fam_titles:
                        pats.add(f"%({sub}) {ft}%")

            family_sub_patterns = sorted({p for pats in family_map.values() for p in pats})

            or_tsq_expr = build_or_tsquery_expr(clean_q)
            rows = await conn.fetch(
                """
                WITH q AS (
                    SELECT plainto_tsquery('simple', $1) AS tsq_plain,
                           websearch_to_tsquery('simple', $1) AS tsq_web,
                           CASE WHEN $7::text <> '' THEN to_tsquery('simple', $7) ELSE NULL::tsquery END AS tsq_or,
                           $1::text AS raw_q,
                           $5::text[] AS needle_patterns,
                           $6::text[] AS family_enh_patterns
                )
                SELECT c.id, c.document_id, c.doc_name, c.page_number,
                       c.section_title, c.chunk_index, c.content, c.contextual_content,
                       (
                           GREATEST(
                               ts_rank_cd(c.tsv, q.tsq_plain),
                               ts_rank_cd(c.tsv, q.tsq_web)
                           ) * 2.0
                           + CASE
                               WHEN q.tsq_or IS NOT NULL THEN ts_rank(c.tsv, q.tsq_or) * 2.5
                               ELSE 0.0
                             END
                           + GREATEST(
                               word_similarity(q.raw_q, c.content),
                               word_similarity(q.raw_q, coalesce(c.section_title, ''))
                           )
                           + CASE
                               WHEN cardinality(q.family_enh_patterns) > 0 AND (
                                   c.content ILIKE ANY(q.family_enh_patterns)
                                   OR coalesce(c.section_title, '') ILIKE ANY(q.family_enh_patterns)
                               )
                               THEN 4.5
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
                    OR (q.tsq_or IS NOT NULL AND c.tsv @@ q.tsq_or)
                    OR q.raw_q <% c.content
                    OR c.content % q.raw_q
                    OR (cardinality(q.needle_patterns) > 0 AND (
                        c.content ILIKE ANY(q.needle_patterns)
                        OR coalesce(c.section_title, '') ILIKE ANY(q.needle_patterns)
                    ))
                    OR (cardinality(q.family_enh_patterns) > 0 AND (
                        c.content ILIKE ANY(q.family_enh_patterns)
                        OR coalesce(c.section_title, '') ILIKE ANY(q.family_enh_patterns)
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
                family_sub_patterns,
                or_tsq_expr,
            )
    return [dict(r) for r in rows], family_map


def reciprocal_rank_fusion(
    dense_rows: list[dict],
    lexical_rows: list[dict],
    k: int = _RRF_K,
    top_n: int = 20,
    lexical_weight: float = 1.0,
    max_per_doc: int | None = None,
) -> list[RetrievedChunk]:
    """Fuse dense and lexical results via RRF with optional needle boost and per-doc diversity cap."""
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

    ordered = sorted(
        merged.values(),
        key=lambda item: (
            -item["rrf_score"],
            item["dense_rank"] if item["dense_rank"] is not None else 999,
            item["lexical_rank"] if item["lexical_rank"] is not None else 999,
        ),
    )

    if max_per_doc is not None and max_per_doc >= 1:
        selected: list[dict] = []
        overflow: list[dict] = []
        doc_counts: dict[str, int] = {}
        for item in ordered:
            did = str(item["row"]["document_id"])
            count = doc_counts.get(did, 0)
            if count < max_per_doc:
                selected.append(item)
                doc_counts[did] = count + 1
                if len(selected) >= top_n:
                    break
            else:
                overflow.append(item)
        if len(selected) < top_n:
            selected.extend(overflow[: top_n - len(selected)])
        ranked = selected
    else:
        ranked = ordered[:top_n]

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


def _chunk_matches_needle(
    chunk: RetrievedChunk,
    needle: str,
    family_map: dict[str, set[str]],
) -> bool:
    haystack = f"{chunk.section_title}\n{chunk.content}".lower()
    low_n = needle.lower()
    for pat in family_map.get(low_n, ()):
        needle_core = pat.strip("%").lower()
        if needle_core in haystack:
            return True
    return low_n in haystack


def select_balanced_top_k(
    scored_chunks: list[RetrievedChunk],
    needles: list[str],
    family_map: dict[str, set[str]],
    k: int = 5,
) -> list[RetrievedChunk]:
    """Ensure multi-code comparisons retain the strongest substantive chunk for each requested code."""
    if not scored_chunks or len(needles) < 2:
        return scored_chunks[:k]

    chosen: list[RetrievedChunk] = []
    seen_ids: set[str] = set()

    for needle in needles[:k]:
        # Prefer substantive non-stub match first; fall back to any match for this code
        match = next(
            (
                c
                for c in scored_chunks
                if c.chunk_id not in seen_ids
                and _chunk_matches_needle(c, needle, family_map)
                and compute_stub_quality_multiplier(c.content, c.section_title) >= 0.99
            ),
            None,
        ) or next(
            (
                c
                for c in scored_chunks
                if c.chunk_id not in seen_ids and _chunk_matches_needle(c, needle, family_map)
            ),
            None,
        )
        if match is not None:
            chosen.append(match)
            seen_ids.add(match.chunk_id)

    for chunk in scored_chunks:
        if len(chosen) >= k:
            break
        if chunk.chunk_id not in seen_ids:
            chosen.append(chunk)
            seen_ids.add(chunk.chunk_id)

    chosen.sort(key=lambda c: (-c.rerank_score, -c.rrf_score))
    return chosen


def _matched_needles_for_chunk(
    chunk: RetrievedChunk,
    needles: list[str],
    family_map: dict[str, set[str]],
) -> list[str]:
    """Return requested control/policy codes matched by this chunk (direct or resolved family)."""
    haystack = f"{chunk.section_title}\n{chunk.content}".lower()
    matched: list[str] = []
    for needle in needles:
        low_n = needle.lower()
        fam_hits = any(pat.strip("%").lower() in haystack for pat in family_map.get(low_n, ()))
        if fam_hits or low_n in haystack:
            matched.append(needle)
    return matched


async def _fetch_boundary_continuations(
    pool: asyncpg.Pool,
    chunks: list[RetrievedChunk],
) -> dict[str, str]:
    """Fetch brief next-chunk continuation when a chunk ends cleanly inside a split control block."""
    split_candidates = [
        c
        for c in chunks
        if compute_stub_quality_multiplier(c.content, c.section_title) >= 0.99
        and _ENHANCEMENT_IN_TEXT_RE.search(c.content[-220:] if len(c.content) > 220 else c.content)
    ]
    if not split_candidates:
        return {}
    doc_ids = list({uuid.UUID(c.document_id) for c in split_candidates})
    pages = list({c.page_number for c in split_candidates})
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT document_id, page_number, chunk_index, section_title, content
            FROM chunks
            WHERE document_id = ANY($1)
              AND page_number = ANY($2)
            """,
            doc_ids,
            pages,
        )
    lookup = {
        (str(r["document_id"]), int(r["page_number"]), int(r["chunk_index"])): (
            str(r["section_title"] or "").strip(),
            str(r["content"]),
        )
        for r in rows
    }
    extras: dict[str, str] = {}
    for c in split_candidates:
        nxt = lookup.get((c.document_id, c.page_number, c.chunk_index + 1))
        if nxt:
            nxt_sec, nxt_txt = nxt
            sec_line = f"{nxt_sec} " if nxt_sec else ""
            extras[c.chunk_id] = f"{sec_line}{nxt_txt[:450]}"
    return extras


_ENHANCEMENT_IN_TEXT_RE = re.compile(r"\(\d+\)\s+[A-Z]{3,}")


async def attach_sibling_context(
    pool: asyncpg.Pool,
    top_chunks: list[RetrievedChunk],
) -> None:
    """Small-to-big context expansion: attach compact adjacent chunk snippets on top-2 chunks."""
    if not top_chunks:
        return

    candidates = top_chunks[:2]
    doc_ids = list({uuid.UUID(c.document_id) for c in candidates})
    pages = list({c.page_number for c in candidates})
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT document_id, page_number, chunk_index, section_title, content
            FROM chunks
            WHERE document_id = ANY($1)
              AND page_number = ANY($2)
            ORDER BY document_id, page_number, chunk_index
            """,
            doc_ids,
            pages,
        )

    lookup: dict[tuple[str, int, int], tuple[str, str]] = {
        (str(r["document_id"]), int(r["page_number"]), int(r["chunk_index"])): (
            str(r["section_title"] or "").strip(),
            str(r["content"]),
        )
        for r in rows
    }
    for chunk in candidates:
        neighbors: list[str] = []
        prev_pair = lookup.get((chunk.document_id, chunk.page_number, chunk.chunk_index - 1))
        next_pair = lookup.get((chunk.document_id, chunk.page_number, chunk.chunk_index + 1))
        if prev_pair:
            prev_sec, prev_txt = prev_pair
            sec_tag = f" | {prev_sec}" if prev_sec else ""
            neighbors.append(f"[Previous excerpt on p. {chunk.page_number}{sec_tag}]\n{prev_txt[:280]}")
        if next_pair:
            next_sec, next_txt = next_pair
            sec_tag = f" | {next_sec}" if next_sec else ""
            neighbors.append(f"[Following excerpt on p. {chunk.page_number}{sec_tag}]\n{next_txt[:320]}")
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
    retrieval_query = strip_ui_phrasing_for_retrieval(nfc_query)
    use_batcher = pipeline_mode == "optimized"
    needles = extract_needle_tokens(retrieval_query)
    lexical_weight = 1.6 if needles else 1.15

    t_ret_start = time.perf_counter()
    if precomputed_embedding is None:
        query_vec, e_batch, e_wait = await embedder.embed_query_with_stats(
            retrieval_query, use_batcher=use_batcher
        )
    else:
        query_vec, e_batch, e_wait = precomputed_embedding, embed_batch_size, embed_wait_ms

    search_limit = 30 if needles else 25
    if pipeline_mode == "optimized":
        dense_rows, (lexical_rows, family_map) = await asyncio.gather(
            _dense_search(
                pool,
                query_vec,
                language=language_filter,
                document_ids=document_ids,
                limit=search_limit,
            ),
            _lexical_search(
                pool,
                retrieval_query,
                language=language_filter,
                document_ids=document_ids,
                limit=search_limit,
                needle_tokens=needles,
            ),
        )
    else:
        dense_rows = await _dense_search(
            pool,
            query_vec,
            language=language_filter,
            document_ids=document_ids,
            limit=search_limit,
        )
        lexical_rows, family_map = await _lexical_search(
            pool,
            retrieval_query,
            language=language_filter,
            document_ids=document_ids,
            limit=search_limit,
            needle_tokens=needles,
        )

    # Balance speed and multi-code recall without saturating CPU ONNX threads
    needs_wide_cap = len(needles) >= 2 or bool(parse_enhancement_needles(needles))
    if pipeline_mode == "optimized":
        rerank_cap = 16 if needs_wide_cap else 12
    else:
        rerank_cap = 22 if needs_wide_cap else 18
    # Prevent 1,000+ page reference PDFs from monopolizing every RRF shortlist slot over concise SOPs
    per_doc_cap = 3 if (not document_ids or len(document_ids) > 1) else None
    fused = reciprocal_rank_fusion(
        dense_rows,
        lexical_rows,
        k=_RRF_K,
        top_n=rerank_cap,
        lexical_weight=lexical_weight,
        max_per_doc=per_doc_cap,
    )
    t_ret_end = time.perf_counter()
    retrieval_ms = (t_ret_end - t_ret_start) * 1000.0

    t_rerank_start = time.perf_counter()
    if fused:
        continuations = await _fetch_boundary_continuations(pool, fused) if needles else {}
        rerank_texts: list[str] = []
        for c in fused:
            text_for_ce = c.contextual_content[:1000]
            matched_codes = _matched_needles_for_chunk(c, needles, family_map) if needles else []
            is_body = compute_stub_quality_multiplier(c.content, c.section_title) >= 0.99
            cont = continuations.get(c.chunk_id)
            if is_body and matched_codes and (family_map or cont):
                code_header = f"[Catalog Control: {', '.join(matched_codes)}]\n"
                tail_note = f"\n{cont[:220]}" if cont else ""
                text_for_ce = f"{code_header}{text_for_ce}{tail_note}"
            rerank_texts.append(text_for_ce[:1200])

        scores, r_batch, r_wait = await reranker.score_with_stats(
            retrieval_query,
            rerank_texts,
            use_batcher=use_batcher,
        )
        for chunk, score in zip(fused, scores, strict=True):
            mult = (
                compute_stub_quality_multiplier(chunk.content, chunk.section_title)
                if needles
                else 1.0
            )
            chunk.rerank_score = float(score) * mult
        fused.sort(key=lambda c: (-c.rerank_score, -c.rrf_score))
        top5 = select_balanced_top_k(fused, needles, family_map, k=5)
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
