"""Corpus-versioned two-tier Redis 7 cache (Tier 1 exact before embed; Tier 2 semantic >=0.98 with identifier & intent guard)."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import numpy as np
import redis.asyncio as aioredis

_SPACE_RE = re.compile(r"\s+")
_CACHE_TTL_SECONDS = 86400
_MAX_SEMANTIC_ENTRIES = 200

# Matches structured control/policy codes (SC-7(4), AC-2(1), SEC01-BP01, Tier-0) and standalone numbers/percentages
_ID_TOKEN_RE = re.compile(
    r"\b[A-Za-z]{1,12}\d*[-\u2010\u2013][A-Za-z0-9]{1,12}(?:\(\d+\))?(?:-[A-Za-z0-9]+)*(?![A-Za-z0-9_])"
    r"|\b\d+(?:\.\d+)?%?(?![A-Za-z0-9_\u0900-\u097F\u0980-\u09FF])"
    r"|[\u09E6-\u09EF\u0966-\u096F]+%?",
    re.UNICODE,
)

# Canonicalizes comparative intent so single-item lookups never satisfy multi-item comparisons
_COMPARATIVE_GROUPS: dict[str, tuple[str, ...]] = {
    "compare": ("compare", "comparison", "comparative", "contrast", "तुलना", "পার্থক্য", "তুলনা"),
    "versus": ("versus", "vs", "vs."),
    "difference": ("difference", "differences", "differ", "distinguish"),
    "both": ("both", "दोनों", "উভয়", "দুটোই"),
}
_WORD_TO_CMP_CANON: dict[str, str] = {
    alias: canon for canon, aliases in _COMPARATIVE_GROUPS.items() for alias in aliases
}
_CMP_WORDS_RE = re.compile(
    r"(?:\bcompare\b|\bcomparison\b|\bcomparative\b|\bcontrast\b|\bversus\b|\bvs\.?\b|\bdifference\b|\bdifferences\b|\bdiffer\b|\bdistinguish\b|\bboth\b|तुलना|दोनों|পার্থক্য|উভয়|দুটোই)",
    re.IGNORECASE | re.UNICODE,
)


@dataclass(slots=True)
class CacheLookupResult:
    """Result of Tier 1 or Tier 2 cache lookup."""

    tier: str  # "tier1_exact" | "tier2_semantic"
    payload: dict[str, Any]
    similarity: float = 1.0


def normalize_query_for_cache(query: str) -> str:
    """Normalize query with NFC Unicode normalization before hashing."""
    nfc = unicodedata.normalize("NFC", query).strip().lower()
    return _SPACE_RE.sub(" ", nfc)


def extract_cache_identifiers(query: str) -> frozenset[str]:
    """Extract normalized policy/control codes, numbers, years, and percentages from a query."""
    norm = normalize_query_for_cache(query)
    # Remove hyphen-free duplicates that appear inside multi-segment codes cleanly
    tokens = {m.group(0).strip(".,;: ") for m in _ID_TOKEN_RE.finditer(norm)}
    return frozenset(tok for tok in tokens if tok)


def extract_comparative_markers(query: str) -> frozenset[str]:
    """Extract canonical comparative intent markers (compare, vs, difference, both, HI/BN equivalents)."""
    norm = normalize_query_for_cache(query)
    found: set[str] = set()
    for match in _CMP_WORDS_RE.finditer(norm):
        raw = match.group(0).lower().rstrip(".")
        found.add(_WORD_TO_CMP_CANON.get(raw, _WORD_TO_CMP_CANON.get(f"{raw}.", raw)))
    return frozenset(found)


def is_semantic_cache_compatible(incoming_query: str, cached_query: str | None) -> bool:
    """Return True iff incoming and cached queries share identical identifiers and comparative intent."""
    inc_ids = extract_cache_identifiers(incoming_query)
    inc_cmp = extract_comparative_markers(incoming_query)
    if not cached_query:
        # Legacy/metadata-less cache entry cannot safely match a query with specific codes or comparisons
        return not inc_ids and not inc_cmp
    cand_ids = extract_cache_identifiers(cached_query)
    cand_cmp = extract_comparative_markers(cached_query)
    return inc_ids == cand_ids and inc_cmp == cand_cmp


def doc_scope_key(document_ids: list[str] | None) -> str:
    """Deterministic scope token for sorted document filter IDs."""
    if not document_ids:
        return "ALL"
    return ",".join(sorted(str(d).strip() for d in document_ids))


def tier1_exact_key(
    corpus_version: int,
    lang: str,
    query: str,
    document_ids: list[str] | None = None,
    model_scope: str | None = None,
) -> str:
    """Build key v{corpus_version}:{lang}:exact:{sha256(normalized_query + sorted_doc_ids)}."""
    norm_q = normalize_query_for_cache(query)
    scope = doc_scope_key(document_ids)
    raw = f"{norm_q}||{scope}" if not model_scope else f"{norm_q}||{scope}||{model_scope}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"v{corpus_version}:{lang}:exact:{digest}"


def tier2_semantic_index_key(
    corpus_version: int,
    lang: str,
    document_ids: list[str] | None = None,
    model_scope: str | None = None,
) -> str:
    """Build key v{corpus_version}:{lang}:sem:{sha256(sorted_doc_ids)}."""
    raw_scope = doc_scope_key(document_ids)
    if model_scope:
        raw_scope = f"{raw_scope}||{model_scope}"
    scope_digest = hashlib.sha256(raw_scope.encode("utf-8")).hexdigest()[:16]
    return f"v{corpus_version}:{lang}:sem:{scope_digest}"


class TwoTierCache:
    """Corpus-versioned two-tier Redis cache with automatic version invalidation."""

    def __init__(
        self,
        redis_client: aioredis.Redis,
        semantic_threshold: float = 0.98,
        ttl_seconds: int = _CACHE_TTL_SECONDS,
    ) -> None:
        self._redis = redis_client
        self.semantic_threshold = semantic_threshold
        self.ttl_seconds = ttl_seconds

    async def get_tier1_exact(
        self,
        corpus_version: int,
        lang: str,
        query: str,
        document_ids: list[str] | None = None,
        model_scope: str | None = None,
    ) -> CacheLookupResult | None:
        """Check Tier 1 exact cache BEFORE query embedding, DB retrieval, or LLM."""
        key = tier1_exact_key(int(corpus_version), lang, query, document_ids, model_scope)
        raw = await self._redis.get(key)
        if not raw:
            return None
        payload = json.loads(raw.decode("utf-8"))
        return CacheLookupResult(tier="tier1_exact", payload=payload, similarity=1.0)

    async def get_tier2_semantic(
        self,
        corpus_version: int,
        lang: str,
        query_embedding: list[float],
        document_ids: list[str] | None = None,
        query_text: str | None = None,
        model_scope: str | None = None,
    ) -> CacheLookupResult | None:
        """Check Tier 2 semantic cache (>=0.98 cosine) guarded by exact identifier/intent parity."""
        idx_key = tier2_semantic_index_key(int(corpus_version), lang, document_ids, model_scope)
        entries = await self._redis.hgetall(idx_key)
        if not entries:
            return None

        q_vec = np.asarray(query_embedding, dtype=np.float32)
        q_norm = float(np.linalg.norm(q_vec))
        if q_norm == 0.0:
            return None
        q_vec = q_vec / q_norm

        best_sim = -1.0
        best_payload: dict[str, Any] | None = None

        for raw_val in entries.values():
            record = json.loads(raw_val.decode("utf-8"))
            if query_text is not None and not is_semantic_cache_compatible(
                query_text, record.get("query_text")
            ):
                continue
            c_vec = np.asarray(record["embedding"], dtype=np.float32)
            c_norm = float(np.linalg.norm(c_vec))
            if c_norm == 0.0 or c_vec.shape != q_vec.shape:
                continue
            sim = float(np.dot(q_vec, c_vec / c_norm))
            if sim > best_sim:
                best_sim = sim
                best_payload = record["payload"]

        if best_payload is not None and best_sim >= self.semantic_threshold:
            return CacheLookupResult(
                tier="tier2_semantic",
                payload=best_payload,
                similarity=best_sim,
            )
        return None

    async def set_both(
        self,
        corpus_version: int,
        lang: str,
        query: str,
        query_embedding: list[float],
        payload: dict[str, Any],
        document_ids: list[str] | None = None,
        model_scope: str | None = None,
    ) -> None:
        """Populate both Tier 1 exact key and Tier 2 semantic index under v{corpus_version}."""
        version = int(corpus_version)
        exact_key = tier1_exact_key(version, lang, query, document_ids, model_scope)
        sem_key = tier2_semantic_index_key(version, lang, document_ids, model_scope)
        q_hash = hashlib.sha256(normalize_query_for_cache(query).encode("utf-8")).hexdigest()[:16]

        pipe = self._redis.pipeline()
        pipe.setex(exact_key, self.ttl_seconds, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

        sem_record = json.dumps(
            {
                "query_text": normalize_query_for_cache(query),
                "embedding": query_embedding,
                "payload": payload,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        pipe.hset(sem_key, q_hash, sem_record)
        pipe.expire(sem_key, self.ttl_seconds)
        await pipe.execute()

        # Keep bounded per-version semantic index size for predictable CPU scan speed
        length = await self._redis.hlen(sem_key)
        if length > _MAX_SEMANTIC_ENTRIES:
            keys = await self._redis.hkeys(sem_key)
            excess = keys[: length - _MAX_SEMANTIC_ENTRIES]
            if excess:
                await self._redis.hdel(sem_key, *excess)
