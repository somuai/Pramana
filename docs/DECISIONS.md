# Architecture Decision Records (ADRs) — Pramana

## ADR-001: PostgreSQL 17 (`pgvector` `halfvec(384)` + `'simple'` + `pg_trgm`) vs. Managed Vector/Search Engines

- **Decision:** Consolidate vector similarity (`halfvec(384)` HNSW) and multilingual lexical search (`to_tsvector('simple', ...)` + `GIN gin_trgm_ops`) inside a single **PostgreSQL 17** database (`pgvector/pgvector:pg17`).
- **Alternatives Considered:**
  1. **AWS OpenSearch Serverless (AOSS):** Requires a minimum baseline capacity of 4 OCUs (2 indexing + 2 search, or 2 OCUs minimum in dev/test mode with HA disabled). At `$0.24/OCU-hour`, a single always-on cluster incurs **`~$345–$350/month` (`4 × $0.24 × 730h = $700.80` HA / `2 × $0.24 × 730h = $350.40` non-HA)** *before* querying a single document—violating FinOps discipline for dev/staging and multi-tenant SME deployments.
  2. **Dedicated Pinecone / Qdrant + separate ElasticSearch:** Splits transactional document metadata, vector state, and lexical indices across two distributed systems, introducing cross-store consistency bugs when documents are added or deleted.
- **Why PostgreSQL 17 Wins Here:**
  - **FinOps Savings:** Eliminates the `~$350/mo` AOSS floor; RDS/Aurora PostgreSQL scales smoothly with transactional workloads.
  - **Atomic Corpus Versioning:** Document insertion/deletion, chunk indexing, and `corpus_state.corpus_version` increments commit in a single ACID transaction, guaranteeing instant Redis cache invalidation without dual-write drift.
  - **50% Vector RAM Reduction:** `halfvec(384)` stores fp16 vectors (768 bytes vs 1,536 bytes per chunk) with HNSW (`m=16, ef_construction=64`) and PG17 `pgvector 0.8+` `hnsw.iterative_scan = relaxed_order` on filtered queries.
  - **Multilingual Safety:** Using PostgreSQL `'simple'` FTS instead of `'english'` prevents English Snowball stemming from mangling Hindi (Devanagari) and Bengali UTF-8 tokens, paired with `pg_trgm` `word_similarity` and strict NFC Unicode normalization.

---

## ADR-002: ONNX CPU Models (`multilingual-e5-small` + `jina-reranker-v2-base-multilingual`)

- **Decision:** Run `intfloat/multilingual-e5-small` (384-dim) and `jinaai/jina-reranker-v2-base-multilingual` via `fastembed` ONNX Runtime CPU, pre-downloaded during `docker build`.
- **Trade-offs & Licensing:**
  - Eliminates multi-GB PyTorch/CUDA dependencies so the backend boots on a CPU-only laptop.
  - `jinaai/jina-reranker-v2-base-multilingual` delivers strong English, Hindi, and Bengali cross-encoder calibration under **CC-BY-NC-4.0**.
  - **Commercial Production Alternative:** For unrestricted commercial deployments, swap `RERANK_MODEL` in `.env` to **`BAAI/bge-reranker-v2-m3`** (**Apache-2.0**, supported natively in `fastembed` via `onnx-community/bge-reranker-v2-m3-ONNX`, INT8 ~0.57 GB) with zero schema or pipeline code changes.
  - Raw cross-encoder logits from FastEmbed `TextCrossEncoder` are normalized via logistic sigmoid (`1 / (1 + exp(-logit))`) before Stage-1 `ABSTENTION_THRESHOLD` gating.

---

## ADR-003: Single-Pass OpenUI Lang Streaming & Two-Stage Hallucination Control

- **Decision:** Stream OpenUI Lang directly from the primary LLM in a single pass with a static KV-cacheable system prompt prefix, backed by a Stage-1 Pre-LLM cross-encoder abstention gate and Stage-2 inline `[doc_name, p. X]` verification.
- **Why Not Two-Pass LLM Formatting:** Adding a second LLM call to convert prose into UI JSON doubles TTFT and generation spend. Single-pass OpenUI Lang (`OpenUIStreamProcessor`) concurrently emits verified UI deltas, strips hallucinated citations before they hit the client WebSocket, and extracts clean prose clauses on `।`, `.`, `?`, `!` boundaries for parallel TTS audio streaming.
- **Standalone Abstention Layout:** `AnswerProse(title?, proseMarkdown?, blocks?)` keeps `title` and `proseMarkdown` optional so `AbstentionCallout` renders cleanly without an empty prose card above it.

---

## ADR-004: `AsyncDynamicBatcher` & Corpus-Versioned Two-Tier Redis Cache

- **Decision:** Coalesce concurrent CPU ONNX embedding (`EMBED_MAX_BATCH_SIZE=16`) and reranking (`RERANK_MAX_BATCH_SIZE=64`, `MAX_WAIT_MS=15`) requests inside `AsyncDynamicBatcher`, fronted by a Two-Tier Redis cache namespaced by `v{corpus_version}:{lang}:`.
- **Rationale:**
  - Under 10+ simultaneous users, individual sequential ONNX calls saturate CPU threads with scheduling overhead. Keeping `RERANK_MAX_BATCH_SIZE=64` ensures one user's 20-pair rerank batch stays intact while coalescing multiple concurrent users into vectorized ONNX passes.
  - Tier 1 exact keys (`v{corpus_version}:{lang}:exact:{sha256(normalized_query + sorted_doc_ids)}`) short-circuit before embedding, DB, or LLM (`$0.00` cost). Tier 2 semantic keys (`>= 0.96` cosine) short-circuit right after query embedding before PG17 retrieval, cross-encoder reranking, and LLM generation.

---

## ADR-005: Enterprise `LLMGateway` (AWS Bedrock Nova 2 Lite + Gemini 3.5 Flash-Lite)

- **Decision:** Abstract streaming generation behind `BaseLLMProvider` supporting `bedrock` (`us.amazon.nova-2-lite-v1:0` with optional `us.amazon.nova-micro-v1:0` tier), `gemini` (`gemini-3.5-flash-lite` via `google-genai >= 3.8.0` Interactions API + `gemini-4-hydrogen` eval judge), and `mock` (offline deterministic CI synthesizer).
- **Security & Compliance:**
  - `BedrockProvider` authenticates exclusively via `boto3.Session()` IAM role / VPC PrivateLink (`converse_stream`), with zero static credentials in source or containers. In production AWS VPCs, egress to `com.amazonaws.<region>.bedrock-runtime` stays strictly on the private AWS backbone via Interface VPC Endpoints (PrivateLink), avoiding public internet transit of enterprise documents.
  - `GeminiProvider` uses `client.aio.interactions.create(..., generation_config={"thinking_level": "minimal"}, stream=True)` and avoids legacy `google-generativeai` and deprecated `temperature`/`top_p`/`top_k` sampling arguments.
  - `LLM_PROVIDER=auto` selects `bedrock -> gemini -> mock`, whereas explicit `bedrock` or `gemini` fails fast on startup if credentials are missing.

---

## ADR-006: Empirical Calibration of `ABSTENTION_THRESHOLD = 0.45`

- **Decision:** Raise `ABSTENTION_THRESHOLD` from the initial `0.25` prior to **`0.45`** based on empirical 45-case multilingual cross-encoder score distributions.
- **Measured Calibration Data (`jinaai/jina-reranker-v2-base-multilingual` sigmoid scores):**
  - **30 Answerable Queries (EN/HI/BN):** `min = 0.5631`, `median = 0.8132`, `max = 0.9445`.
  - **15 Unanswerable & Adversarial Queries (EN/HI/BN):** `min = 0.0249`, `median = 0.0979`, `max = 0.4022` (at `0.25`, two adversarial prompt-injection probes `unans_05=0.272` and `unans_15=0.402` leaked past Stage 1).
- **Rationale:** Setting `ABSTENTION_THRESHOLD = 0.45` sits squarely in the `0.1609` separation gap (`[0.4022, 0.5631]`), achieving **100.0% unanswerable rejection** (`15/15` Stage-1 `$0.00` short-circuits) alongside **100.0% Recall@5** and **96.67% Answer Accuracy** with zero false abstentions on answerable queries.
