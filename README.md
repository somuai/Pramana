# Pramana — Enterprise Multilingual Hybrid RAG, Generative UI & Voice Assistant

**Pramana** is an enterprise AI knowledge workspace built on **PostgreSQL 17 (`pgvector` `halfvec(384)` HNSW + `'simple'`/`pg_trgm` Indic search)**, **ONNX CPU dynamic micro-batching**, **corpus-versioned two-tier Redis caching with identifier guards**, **two-stage hallucination control**, **single-pass OpenUI Lang streaming**, and **multilingual voice (`EN` / `HI` / `BN`)**. Every component—database migrations, ONNX embeddings and reranker weights, FastAPI backend, Redis cache/rate limiter, and Vite frontend—boots locally on a **CPU-only laptop** via a single `docker compose up --build` command.

![Pramana 3-Pane Light Editorial Workspace](./docs/screenshots/pramana_workspace_1440.png)

---

## Architecture Overview

Pramana separates retrieval correctness, latency optimization, and single-pass UI/audio generation behind an async FastAPI core (`backend/app/main.py`) with end-to-end `X-Request-ID` tracing and OpenTelemetry instrumentation (`backend/app/core/logging.py`).

![Pramana High-Level System Topology](./docs/diagrams/system-topology.svg)

*Full interactive diagrams—System Topology, Six-Stage Evidence & Voice Funnel, and PostgreSQL 17 Schema ERD—live in [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md).*

---

## Core Engineering Design

- **Multilingual Hybrid Search & 300+ Page Needle Retrieval (`backend/app/retrieval/hybrid.py`):**
  - Runs dense `halfvec(384)` HNSW (`m=16, ef_construction=64`, `SET LOCAL hnsw.iterative_scan = relaxed_order;` on filtered scans) and lexical PostgreSQL `'simple'` FTS + `GIN (content gin_trgm_ops)` queries concurrently over `asyncpg`. `'english'` FTS is never used so Devanagari and Bengali UTF-8 tokens stay uncorrupted; `NFC` Unicode normalization is applied identically at ingest and query time.
  - Fuses top-25 dense and top-25 lexical candidates using Reciprocal Rank Fusion (`k=60`), boosting exact policy/control identifiers (`AC-2(1)`, `SC-7(4)`, `SEC01-BP01`) inside lexical RRF before reranking the top-20 via `jinaai/jina-reranker-v2-base-multilingual` (ONNX CPU) and expanding top-5 winners with same-page sibling chunks (`chunk_index ± 1`).
  - Tested on dense multi-hundred-page enterprise PDFs spanning 1,775 pages (`wellarchitected-framework.pdf` `1,136p`, `NIST.SP.800-53r5.pdf` `492p`, `RIL-Integrated-Annual-Report-2025-26.pdf` `147p`).

- **Micro-Batching & Guarded Corpus-Versioned Caching (`backend/app/core/batcher.py`, `backend/app/core/cache.py`):**
  - Coalesces concurrent ONNX calls across users via `AsyncDynamicBatcher` (`EMBED_MAX_BATCH_SIZE=16`, `RERANK_MAX_BATCH_SIZE=64`, `MAX_WAIT_MS=15`).
  - Checks Redis keys namespaced by live PostgreSQL `v{corpus_version}:{lang}:`: **Tier 1** matches SHA-256 `(normalized_query + sorted_doc_ids)` pre-embed (`~3 ms`, `$0.00`); **Tier 2** checks cosine similarity (`>= 0.98`) post-embed plus an identifier/comparative-intent guard so distinct control queries (`SC-7(4)` vs. `SC-7(5)` or comparative follow-ups) never collide across cached embeddings.
  - Atomically increments `corpus_state.corpus_version` inside document insert/delete transactions so stale caches invalidate instantaneously.

- **Two-Stage Hallucination Control & Multi-Provider `LLMGateway` (`backend/app/generation/`):**
  - **Stage 1 (`abstention.py`):** Short-circuits out-of-corpus queries when `max(top5_rerank_scores) < ABSTENTION_THRESHOLD` (`0.45`) before calling any LLM (`$0.00` spend), emitting standalone `AbstentionCallout` inside `root = Stack([callout])`.
  - **Stage 2 (`openui_stream.py`, `openui_spec.py`, `openui_prompt.py`):** Loads a curated CLI-generated OpenUI 1.0 schema (`openui_system_prompt.txt` / `openui_spec.json`, `28` dashboard components on `Stack` root compacted at load time) paired with a `3,600`-char retrieved context budget (`3,843` live input tokens on multi-control NIST turns) so single-pass OpenUI generation (`CardHeader`, `MarkDownRenderer`, `SnippetCardBlock`, `BarChart`, `LineChart`, `Tabs`, `Table`, `Accordion`, `FollowUpBlock`, `@OpenSource` action) streams with inline `[doc_name, p. X]` verification while preserving OpenUI array literals and stripping unverified citations.
  - **Providers (`llm_gateway.py`):** `LLM_PROVIDER=auto` keeps single-provider consistency on AWS `bedrock` (`us.amazon.nova-2-lite-v1:0` via IAM/PrivateLink) with automatic failover to `gemini` (`gemini-3.5-flash-lite` via `google-genai >= 3.8.0` Interactions API) or `mock`. Users can also switch explicitly between `Auto`, `Nova 2`, and `Gemini 3.5` in the top bar. Explicit `bedrock` or `gemini` configuration fails fast on startup if credentials are missing.

- **Multi-Turn Memory, Clarification Triage & In-App PDF Reader (`backend/app/core/sessions.py`, `backend/app/retrieval/contextualizer.py`, `frontend/src/components/DocumentViewerDrawer.tsx`):**
  - Persists `chat_sessions` and `chat_messages` in PostgreSQL 17 and rewrites follow-up queries using strictly prior user turns (filtering any trailing duplicate current turn and resolving switching control codes such as `SC-7(4)` → `SC-7(5)` deterministically without trusting prior assistant answers as factual evidence).
  - Separates pedagogical/clarification follow-ups (*"I don't understand it, explain it"*, *"मुझे समझ नहीं आया, समझाओ"*, *"ami bujhte parini, bujhiye bolo"*) from the retrieved topic so cross-encoder reranking stays grounded on the underlying subject, bypasses stale Tier-1/Tier-2 cache replay, guides empty-session confusion cleanly at `$0.00`, and supports cross-lingual language switching (`EN`/`HI`/`BN` including romanized Hinglish & Banglish).
  - Streams uploaded files inline (`GET /api/documents/{id}/file#page=N`) for slide-over PDF inspection and citation-to-page jumping.

- **Parallel Multilingual Voice (`backend/app/voice/`):**
  - Lazy-loads `faster-whisper` (`small`, `int8`, Silero VAD + direct PyAV float32 resampling; `PRELOAD_STT=false`) on first speech request to keep text-only memory compact (~1 GB saved), and filters silent/near-zero RMS room hum and common Whisper phantom phrases (*"Thank you."*) before invoking retrieval.
  - Detects English, Hindi, Bengali, Hinglish, Banglish, and explicit target language switches (`"in Hindi"`, `"Banglay"`) across `Auto` voice mode, strips OpenUI DSL/markdown/`[doc, p. X]` tags via `openui_stream.py`, and dispatches completed clauses (`।`, `.`, `?`, `!`) concurrently to `edge-tts` (`en-IN-NeerjaNeural`, `hi-IN-SwaraNeural`, `bn-IN-TanishaaNeural`) over `/ws/chat` with immediate `barge_in` cancellation.

- **Atomic Redis Sliding-Window Rate Limiter (`backend/app/core/rate_limit.py`):**
  - Enforces Lua `ZSET` sliding-window quotas per `X-API-Key` SHA-256 digest or client IP across HTTP (`15/60s` uploads, `60/60s` `/api/chat`, `180/60s` general `/api/*`) and `/ws/chat` messages (`60/60s`), attaching `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and `429` + `Retry-After` responses.
  - Fails open gracefully on Redis connection errors and supports constant-time `X-Benchmark-Run` bypass gating (`BENCHMARK_BYPASS_TOKEN`) for load tests.

- **Warm Paper & Ink OpenUI 1.0 + VantaUI Workspace ([`DESIGN.md`](./DESIGN.md)):**
  - Light editorial 3-pane layout (`#FFFFFF` reading canvas, `#F7F6F3` stone rails, `1px solid #E6E4DF` hairlines, `#1D4ED8` cobalt citation/focus accent) built on curated OpenUI 1.0 components (`Stack` root, `@OpenSource` inspector deep-linking, inline `#pramana-cite/` pills, `legacyAdapter.ts` backward compatibility for archived chats, word-wrapped KPI cards & tables), VantaUI `@base-ui/react` primitives, `motion/react`, GSAP spotlights/waterfalls, `<NumberFlow />`, and `@formkit/auto-animate`.

---

## Quickstart (CPU-Only Laptop)

```bash
cp .env.example .env   # Optional: configure AWS IAM/credentials or GEMINI_API_KEY
docker compose up --build -d
```

Open **http://localhost:80**. On first boot (`AUTO_SEED_CORPUS=true`), the 14 seeded English, Hindi, and Bengali documents in `data/corpus/` are automatically ingested with SHA-256 deduplication and startup `384`-dimension schema verification.

| Service | Container | Port | Purpose |
| :--- | :--- | :---: | :--- |
| `postgres` | `pramana-postgres` | `5432` | `pgvector/pgvector:pg17` with `vector` + `pg_trgm` extensions (`halfvec(384)` HNSW + `'simple'` FTS) |
| `redis` | `pramana-redis` | `6380→6379` | Corpus-versioned Tier-1/Tier-2 cache + atomic Lua sliding-window rate limiter |
| `backend` | `pramana-backend` | `8000` | FastAPI async core, FastEmbed ONNX CPU models, Whisper VAD, Edge-TTS, `LLMGateway` |
| `frontend` | `pramana-frontend` | `80` | Nginx static build serving React 19 + OpenUI 1.0 workspace & proxying `/api` and `/ws/chat` |

### Common Commands (`Makefile`)

```bash
make up          # Copy .env if missing and run docker compose up --build -d
make ps          # Inspect container health status
make test        # Run all 49 pytest tests inside pramana-backend
make eval        # Run 45-case multilingual evaluation suite (EN/HI/BN + unanswerables)
make bench       # Run 10-user concurrent benchmark and update docs/BENCHMARK_REPORT.md
make seed        # Deterministically regenerate/ingest the 14-doc seed corpus
make down        # Stop stack
```

---

## API Surface

| Endpoint | Protocol / Method | Rate Limit | Description |
| :--- | :--- | :---: | :--- |
| `/health`, `/api/health` | `GET` | Exempt / `180/60s` | DB/Redis connectivity, active LLM provider/model, `corpus_version`, `stt_loaded` |
| `/api/documents/upload` | `POST` | `15/60s` | Ingest PDF/TXT (`batch_size=64`, SHA-256 idempotent, atomic `corpus_version++`) |
| `/api/documents` | `GET` | `180/60s` | List indexed documents and metadata |
| `/api/documents/{id}` | `DELETE` | `180/60s` | Delete document + cascade chunks + increment `corpus_version` |
| `/api/documents/{id}/file` | `GET`, `HEAD` | `180/60s` | Inline original PDF/TXT stream for the slide-over viewer |
| `/api/sessions` | `GET` | `180/60s` | List persistent multi-turn chat sessions |
| `/api/sessions/{id}` | `GET`, `DELETE` | `180/60s` | Retrieve conversation turn history or delete session |
| `/api/chat` | `POST` | `60/60s` | Non-streaming JSON RAG turn (used by benchmarks/evals & REST callers) |
| `/ws/chat` | `WebSocket` | `60/60s` msgs | Real-time streaming `stage`, `citations`, `ui_delta`, `audio_chunk`, `done`, and `barge_in` |
| `/api/voice/stt`, `/api/voice/transcribe` | `POST` | `180/60s` | Lazy-loaded `faster-whisper` (`small`, `int8`, Silero VAD) or Gemini transcription |
| `/api/voice/tts` | `POST` | `180/60s` | Multilingual `edge-tts` / Gemini / fallback WAV synthesis |
| `/api/openui/schema` | `GET` | `180/60s` | Authoritative OpenUI component schema manifest (synced 1:1 with frontend) |
| `/api/metrics` | `GET` | `180/60s` | Aggregated `query_logs` latency, batch-size, cache-tier, and USD spend telemetry |

---

## Repository Structure

```text
Pramana/
├── backend/app/
│   ├── api/            # REST & WebSocket routers (chat_ws, chat_http, documents, sessions, voice)
│   ├── core/           # Config, asyncpg schema/guards, Redis cache, Lua rate limiter, batcher, OTel
│   ├── ingestion/      # PDF/TXT parser, recursive chunker, contextual headers, batch ingestion
│   ├── retrieval/      # FastEmbed ONNX embedder/reranker, hybrid PG17 RRF search, contextualizer
│   ├── generation/     # LLMGateway (Bedrock/Gemini/Mock), OpenUI spec/stream, citation verifier, abstention
│   └── voice/          # EN/HI/BN language detector, lazy Whisper VAD STT, clause-streamed Edge-TTS
├── frontend/src/
│   ├── components/     # 3-pane workspace, ExecutionStepper, DocumentViewerDrawer, motion & VantaUI primitives
│   ├── hooks/          # WebSocket frame consumer & Web Audio gapless TTS playback + barge-in
│   ├── openui/         # Curated OpenUI 1.0 library, AbstentionCallout, citation pills & legacyAdapter
├── infra/postgres/     # PostgreSQL 17 initialization SQL (pgvector, pg_trgm, HNSW & GIN indexes)
├── scripts/            # Deterministic 14-doc EN/HI/BN corpus generator (generate_seed_corpus.py)
├── evals/              # 45-case multilingual accuracy/recall/citation/abstention suite
├── benchmarks/         # 10-user cold vs warm concurrency harness generating docs/BENCHMARK_REPORT.md
├── tests/              # 49 pytest tests across functional/, regression/, and performance/
└── docs/               # ARCHITECTURE.md, DECISIONS.md, BENCHMARK_REPORT.md, LIMITATIONS_AND_PRODUCTION.md, diagrams/
```

---

## Verified Tests, Evals & Benchmarks

- **Automated Test Suite (`make test`):** **49 pytest tests** (`29` functional, `17` regression, `3` performance), covering ingestion idempotency, OpenUI 1.0 CLI spec/frontend parity, HTTP/WS Redis sliding-window `429` enforcement & fail-open recovery, voice STT/TTS call-stack extraction, Whisper silence/phantom-phrase rejection, Hinglish/Banglish & pedagogical clarification triage, session history & duplicate-turn contextualizer guards, Tier-2 control-ID cache isolation (`SC-7(4)` vs. `SC-7(5)`), Stage-1 abstention & JSON-array-safe citation verification, and 10-user concurrent throughput + latency gates.
- **Pre-OpenUI 1.0 Historical 45-Case Multilingual Eval & 10-User Benchmark Runs (`us.amazon.nova-2-lite-v1:0`, see [`BENCHMARK_REPORT.md`](./docs/BENCHMARK_REPORT.md) for full run metadata):**
  - *Note:* The full 45-case `make eval` and 10-user `make bench` tables below were recorded on the pre-OpenUI-1.0 pipeline (v107, 14 docs); after migrating to the compacted 28-component OpenUI 1.0 catalog and capping context/rerank budgets, live cold 2-turn `SC-7(5)` comparison telemetry on the 17-doc / 1,775+ page NIST+AWS+Reliance corpus measured `3,843` input tokens (`$0.00031` / `5,740.2 ms` end-to-end / `1,169 ms` cross-encoder rerank on CPU Docker Compose).
  - **Retrieval Recall@5:** `100.0%` (target `≥ 85%`)
  - **Answer Accuracy (Answerable):** `96.7%` across `EN` (`100.0%`), `HI` (`83.3%`), and `BN` (`100.0%`) (target `≥ 85%`)
  - **Source Citation Accuracy:** `93.3%` (target `≥ 90%`)
  - **Unanswerable Rejection Rate:** `100.0%` (`15/15` blocked at Stage 1 at `$0.00` LLM cost, target `≥ 90%`)
- **10-User Concurrency & Latency Benchmark (`make bench` on CPU Docker Compose with `us.amazon.nova-2-lite-v1:0`, [`BENCHMARK_REPORT.md`](./docs/BENCHMARK_REPORT.md)):**
  - **10-User Shared Baseline P95:** `11,175.1 ms` (`100.0%` success)
  - **Optimized Cold-Cache Concurrent P95:** `8,774.4 ms` (**21.5% E2E reduction**, **37.4% pipeline-only reduction**, `100.0%` success)
  - **Optimized Warm-Cache Concurrent P95:** `4,286.2 ms` P95 / `27.0 ms` P50 (**61.6% E2E reduction**, `$0.0238 / 1k` queries = `80.1%` cost savings vs. baseline `$0.1194 / 1k`, `100.0%` success)
  - **Single-Stream Isolated Pipeline Reduction:** `935.7 ms` vs. `6,645.5 ms` (**85.9% reduction**)

---

## Documentation

- [`DESIGN.md`](./DESIGN.md) — Visual, typographic, and motion contract
- [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) — System topology, 6-stage evidence/voice funnel, and physical database ERD
- [`docs/DECISIONS.md`](./docs/DECISIONS.md) — Architecture decision records and FinOps TCO (`pgvector` vs. OpenSearch Serverless)
- [`docs/BENCHMARK_REPORT.md`](./docs/BENCHMARK_REPORT.md) — Full 10-user P50/P95/P99 latency, batching, cache, and cost telemetry
- [`docs/LIMITATIONS_AND_PRODUCTION.md`](./docs/LIMITATIONS_AND_PRODUCTION.md) — CPU constraints, model licensing (`BAAI/bge-reranker-v2-m3`), and Enterprise SOC 2 / GDPR / NIST AI RMF / OWASP LLM Top 10 production-readiness audit
