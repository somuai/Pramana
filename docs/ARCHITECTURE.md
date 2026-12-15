# Pramana System Architecture

Pramana is a production-grade Enterprise AI Knowledge Assistant combining multilingual hybrid retrieval on **PostgreSQL 17 (`pgvector` + `pg_trgm`)**, **ONNX CPU micro-batched inference**, **corpus-versioned two-tier Redis caching with identifier/intent guards**, **two-stage hallucination control**, **single-pass OpenUI Lang streaming**, **full in-app PDF inspection**, and **parallel clause-boundary multilingual voice (English, Hindi, Bengali)**.

---

## 1. High-Level System Topology

![Pramana High-Level System Topology](./diagrams/system-topology.svg)

*Interactive editorial view (with architecture summary cards): [system-topology.html](./diagrams/system-topology.html)*

---

## 2. Six-Stage Evidence & Voice Grounding Funnel

![Six-Stage Evidence and Voice Grounding Funnel](./diagrams/rag-pipeline-funnel.svg)

*Interactive funnel view (with zero-cost exits & precision cards): [rag-pipeline-funnel.html](./diagrams/rag-pipeline-funnel.html)*

1. **Contextual Follow-Up Rewriting:** Prior user turns (`chat_messages`) are condensed into a standalone retrieval query (`raw_query` → `rewritten_query`) without passing prior assistant claims as factual evidence.
2. **Corpus-Versioned Two-Tier Cache:** Reads live `corpus_version` from PostgreSQL 17 (`v{corpus_version}:{lang}:*`). Tier 1 exact keys check SHA-256 pre-embed; Tier 2 semantic keys require `>= 0.98` cosine similarity **plus** identical extracted control/numeric identifiers (`SC-7(4)` ≠ `SC-7(5)`) and comparative intent markers.
3. **Hybrid Retrieval + 300-Page Needle Boost + Sibling Expansion:** Concurrent `halfvec(384)` HNSW (`SET LOCAL hnsw.iterative_scan = relaxed_order;` when filtered) and `'simple'` FTS + `pg_trgm` trigram search fused via RRF ($k=60$, `lexical_weight=1.6` when policy/control codes are present), reranked by `jinaai/jina-reranker-v2-base-multilingual`, and expanded with adjacent same-page `chunk_index ± 1` sibling context.
4. **Two-Stage Grounding & Parallel Voice:** Stage 1 short-circuits `< ABSTENTION_THRESHOLD` (`0.45`) at `$0.00`; Stage 2 streams OpenUI Lang in a single pass, strips unverified `[doc_name, p. X]` brackets, and feeds clean prose clauses (`। . ? !`) to background `edge-tts` synthesis.

---

## 3. PostgreSQL 17 Physical Schema & Indexes

![PostgreSQL 17 Physical Database Schema and Foreign Keys](./diagrams/postgres-schema-er.svg)

*Interactive DDL schema view: [postgres-schema-er.html](./diagrams/postgres-schema-er.html)*

| Table | Purpose & Key Invariants |
| :--- | :--- |
| `documents` | SHA-256 hash idempotency (`file_hash UNIQUE`), original files persisted in `data/uploads/` and streamed inline via `GET /api/documents/{id}/file`. |
| `chunks` | 1-indexed pages, `halfvec(384)` HNSW (`m=16, ef_construction=64`), generated `to_tsvector('simple', ...)` GIN, and `GIN (content gin_trgm_ops)`. |
| `corpus_state` | Singleton epoch counter (`id = 1`) atomically incremented on every document insert/delete transaction to invalidate stale Redis cache entries. |
| `chat_sessions` / `chat_messages` | Persistent multi-turn workspace history storing user prompts, `openui_raw`, `citations_json`, and `telemetry_json` across reloads. |
| `query_logs` | Request-level telemetry (`X-Request-ID`, `pipeline_mode`, `cache_tier`, `retrieval_ms`, `rerank_ms`, `ttft_ms`, `ttfa_ms`, `batch_size`, `estimated_usd`). |

---

## 4. Workspace Preview (1440px Light Editorial UI)

![Pramana 3-Pane Light Editorial Workspace](./screenshots/pramana_workspace_1440.png)
