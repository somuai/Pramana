<p align="middle">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="./docs/brand/pramana-horizontal-reversed.svg" />
    <source media="(prefers-color-scheme: light)" srcset="./docs/brand/pramana-horizontal.svg" />
    <img src="./docs/brand/pramana-horizontal.svg" alt="Pramana — Verified Enterprise Knowledge" height="44" />
  </picture>
</p>



[![License: MIT](https://img.shields.io/badge/License-MIT-1D4ED8.svg?style=flat-square)](./LICENSE)
[![Python 3.12 · FastAPI](https://img.shields.io/badge/Python_3.12-FastAPI-18181B.svg?style=flat-square)](./backend)
[![PostgreSQL 17 · pgvector](https://img.shields.io/badge/PostgreSQL_17-pgvector_HNSW-18181B.svg?style=flat-square)](./infra/postgres/init.sql)
[![React 19 · OpenUI 1.0](https://img.shields.io/badge/React_19-OpenUI_1.0-18181B.svg?style=flat-square)](./frontend)
[![Multilingual · EN HI BN](https://img.shields.io/badge/Multilingual-EN_%7C_HI_%7C_BN-166534.svg?style=flat-square)](./backend/app/voice)
[![LLM · Bedrock Nova & Gemini 3.5](https://img.shields.io/badge/LLM-Bedrock_Nova_%7C_Gemini_3.5-52525B.svg?style=flat-square)](./backend/app/generation/llm_gateway.py)

**Pramana** is a self-hosted enterprise knowledge workspace designed for verified answers across multi-hundred-page PDFs in **English, Hindi, and Bengali**. It combines **PostgreSQL 17 hybrid retrieval (`pgvector` `halfvec(384)` HNSW + `'simple'`/`pg_trgm` lexical fusion)**, **ONNX CPU dynamic micro-batching**, **corpus-versioned two-tier Redis caching with identifier guards**, **two-stage hallucination control**, **single-pass OpenUI Lang generative dashboards**, and **parallel multilingual voice streaming**—all booting cleanly on a **CPU-only laptop** with a single `docker compose up --build -d` command.

![Pramana 3-Pane Light Editorial Workspace](./docs/screenshots/pramana_workspace_1440.png)

---

## Capabilities at a Glance

| Layer | Implementation | Key Guarantee |
| :--- | :--- | :--- |
| **Hybrid Retrieval** | Parallel `halfvec(384)` HNSW (`m=16, ef_construction=64`) + `'simple'` FTS + `pg_trgm` + RRF (`k=60`) | Preserves Hindi (Devanagari) & Bengali UTF-8 tokens (`NFC`); pinpoints exact policy codes (`SC-7(5)`, `AC-2(1)`, `SEC01-BP01`) across 1,775+ pages |
| **CPU Inference** | `intfloat/multilingual-e5-small` + `jinaai/jina-reranker-v2-base-multilingual` (ONNX CPU) | Coalesced across concurrent users via `AsyncDynamicBatcher` (`16` embed / `64` rerank, `15 ms` max wait) |
| **Two-Tier Cache** | Redis keys namespaced by live Postgres `v{corpus_version}:{lang}:` | Pre-embed Tier-1 SHA-256 exact match (`~3 ms`, `$0.00`) + post-embed Tier-2 cosine (`≥ 0.98`) with control-ID & comparative-intent isolation |
| **Hallucination Control** | Stage-1 Pre-LLM reranker threshold (`0.45`) + Stage-2 OpenUI `[doc_name, p. X]` verifier | Short-circuits out-of-corpus queries before calling any LLM (`$0.00`) and strips unverified citations while keeping OpenUI arrays valid |
| **Generative UI** | Single-pass curated OpenUI 1.0 schema (`Stack`, `CardHeader`, `Table`, `BarChart`, `LineChart`, `Tabs`, `Accordion`, `@OpenSource`) | Zero secondary formatting LLM call; streams interactive widgets in Warm Paper & Ink (`#FFFFFF` / `#F7F6F3` / `#1D4ED8`) with full slide-over PDF `#page=N` jumping |
| **Multilingual Voice** | Lazy-loaded `faster-whisper` (`small`, `int8`, Silero VAD + PyAV) + clause-streamed `edge-tts` (`EN`/`HI`/`BN`) | Filters silence/phantom hallucinations; detects script, Hinglish, Banglish, and explicit target language switches; instant WebSocket `barge_in` |
| **Multi-Turn Memory** | PostgreSQL `chat_sessions` / `chat_messages` + strictly-prior-turn contextual rewriter | Resolves follow-ups (`SC-7(4)` → `SC-7(5)` or *"explain it"* / *"samjhao"*) cleanly without treating prior answers as facts |
| **Security & Quotas** | Atomic Redis Lua `ZSET` sliding-window limiter (`429` + `Retry-After`) + IAM/VPC `LLMGateway` | `15/60s` uploads, `60/60s` chat/WS, `180/60s` reads; fails open if Redis disconnects; fails fast on misconfigured explicit providers |

---

## Architecture Overview

Pramana separates retrieval correctness, latency optimization, and single-pass UI/audio generation behind an async FastAPI core (`backend/app/main.py`) with `X-Request-ID` propagation and OpenTelemetry spans (`backend/app/core/logging.py`).

![Pramana High-Level System Topology](./docs/diagrams/system-topology.svg)

> Full visual blueprints—System Topology, Six-Stage Evidence & Voice Funnel, and PostgreSQL 17 Physical Schema ERD—live in [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md).

---

## Quickstart (CPU-Only Laptop)

```bash
git clone https://github.com/somuai/Pramana.git
cd Pramana
cp .env.example .env   # Optional: configure AWS IAM/credentials or GEMINI_API_KEY
docker compose up --build -d
```

Open **`http://localhost:80`**. On first boot (`AUTO_SEED_CORPUS=true`), the 14 seeded English, Hindi, and Bengali documents in [`data/corpus/`](./data/corpus) ingest automatically with SHA-256 deduplication and startup `384`-dimension schema verification.

| Service | Container | Port | Responsibility |
| :--- | :--- | :---: | :--- |
| `postgres` | `pramana-postgres` | `5432` | `pgvector/pgvector:pg17` with `vector` + `pg_trgm` (`halfvec(384)` HNSW + `'simple'` FTS + chat sessions) |
| `redis` | `pramana-redis` | `6380→6379` | Live `corpus_version`-namespaced Tier-1/Tier-2 cache + atomic Lua sliding-window rate limiter |
| `backend` | `pramana-backend` | `8000` | Async FastAPI, FastEmbed ONNX CPU models, Whisper VAD STT, Edge-TTS, `LLMGateway`, `pramana` CLI |
| `frontend` | `pramana-frontend` | `80` | Nginx static build serving React 19 + OpenUI 1.0 workspace & proxying `/api` + `/ws/chat` |

---

## Terminal CLI (`pramana`) & Developer Commands

Run grounded queries, service diagnostics, and corpus inspection directly from your host terminal (`./pramana`) or inside the backend container (`pramana`):

```bash
./pramana --version                                  # Pramana 1.0.0
./pramana health                                     # Provider, model, corpus_version & DB/Redis status
./pramana docs                                       # List indexed PDF/TXT sources
./pramana search "What does NIST SC-7(5) require?"   # Grounded prose, [Doc, p. X] citations & telemetry

# Run inside Docker container:
docker compose exec -T backend pramana search "What are the Tier-0 RPO and RTO targets?"
```

### `Makefile` Workflows

```bash
make up          # Copy .env if missing and run docker compose up --build -d
make ps          # Inspect container health status
make test        # Run the full pytest suite inside pramana-backend
make eval        # Run 45-case multilingual evaluation suite (EN/HI/BN + unanswerables)
make bench       # Run 10-user concurrent benchmark and update docs/BENCHMARK_REPORT.md
make seed        # Deterministically regenerate/ingest the 14-doc seed corpus
make down        # Stop stack
```

---

## Core Engineering Deep Dive

- **300+ Page Enterprise Needle Retrieval ([`hybrid.py`](./backend/app/retrieval/hybrid.py), [`contextualizer.py`](./backend/app/retrieval/contextualizer.py)):**
  - Executes dense `halfvec(384)` HNSW (`SET LOCAL hnsw.iterative_scan = relaxed_order;`) and lexical `'simple'` + `pg_trgm` searches concurrently over `asyncpg`, fusing top-25 candidates via RRF (`k=60`) with dynamic lexical boosting for policy codes and shortlisting `30` candidates when alphanumeric identifiers appear.
  - Downranks withdrawn cross-reference stubs and front-matter errata rows while expanding winning top-5 chunks with adjacent same-page siblings (`chunk_index ± 1`).
  - Tested across dense multi-hundred-page enterprise PDFs totaling 1,775 pages (`wellarchitected-framework.pdf` `1,136p`, `NIST.SP.800-53r5.pdf` `492p`, `RIL-Integrated-Annual-Report-2025-26.pdf` `147p`).
- **Two-Stage Hallucination Control & Multi-Provider `LLMGateway` ([`llm_gateway.py`](./backend/app/generation/llm_gateway.py), [`openui_stream.py`](./backend/app/generation/openui_stream.py)):**
  - `LLM_PROVIDER=auto` pins single-provider consistency to AWS Bedrock (`us.amazon.nova-2-lite-v1:0` via IAM/PrivateLink) with automatic failover to Gemini (`gemini-3.5-flash-lite` via `google-genai >= 3.8.0` Interactions API) or `mock`, plus a live UI switcher (`Auto | Nova 2 | Gemini 3.5`).
  - Curated CLI-generated OpenUI 1.0 catalog (`openui_system_prompt.txt` / `openui_spec.json`, `28` components on `Stack` root) enforces Inverted Pyramid layouts (*Executive Headline → Metric KPIs → Scannable Table/Chart → Accordion Details → Verified Follow-ups*).

---

## API Surface

| Endpoint | Protocol / Method | Rate Limit | Description |
| :--- | :--- | :---: | :--- |
| `/health`, `/api/health` | `GET` | Exempt / `180/60s` | DB/Redis connectivity, active LLM provider/model, `corpus_version`, `stt_loaded` |
| `/api/documents/upload` | `POST` | `15/60s` | Ingest PDF/TXT (`batch_size=64`, SHA-256 idempotent, encrypted/scanned PDF guards, `corpus_version++`) |
| `/api/documents` | `GET` | `180/60s` | List indexed documents and metadata |
| `/api/documents/{id}` | `DELETE` | `180/60s` | Delete document + cascade chunks + increment `corpus_version` |
| `/api/documents/{id}/file` | `GET`, `HEAD` | `180/60s` | Inline original PDF/TXT stream for the slide-over viewer (`#page=N`) |
| `/api/sessions`, `/api/sessions/{id}` | `GET`, `DELETE` | `180/60s` | List, retrieve, or delete persistent multi-turn chat sessions |
| `/api/chat` | `POST` | `60/60s` | Non-streaming JSON RAG turn (REST callers, CLI, evals, benchmarks) |
| `/ws/chat` | `WebSocket` | `60/60s` msgs | Real-time streaming `stage`, `citations`, `ui_delta`, `audio_chunk`, `done`, `ping`, and `barge_in` |
| `/api/voice/stt`, `/api/voice/tts` | `POST` | `180/60s` | Lazy-loaded `faster-whisper` (`int8` + Silero VAD) STT and multilingual `edge-tts` synthesis |
| `/api/openui/schema`, `/api/metrics` | `GET` | `180/60s` | Authoritative OpenUI component schema manifest & `query_logs` telemetry |

---

## Verified Tests, Evals & Benchmarks

- **Automated Test Suite (`make test`):** Verified functional, regression, and performance `pytest` coverage across ingestion idempotency, OpenUI 1.0 CLI spec/frontend parity, HTTP/WS Redis sliding-window `429` enforcement & fail-open recovery, voice STT/TTS call-stack extraction, Whisper silence/phantom-phrase guards, Hinglish/Banglish & pedagogical clarification triage, session history & duplicate-turn contextualizer guards, Tier-2 control-ID cache isolation (`SC-7(4)` vs. `SC-7(5)`), CLI commands (`test_cli.py`), Stage-1 abstention & array-safe citation verification, and 10-user concurrent load gates.
- **Pre-OpenUI 1.0 Historical 45-Case Multilingual Eval & 10-User Benchmark (`us.amazon.nova-2-lite-v1:0`, see [`BENCHMARK_REPORT.md`](./docs/BENCHMARK_REPORT.md)):**
  - *Note:* The 45-case `make eval` and 10-user `make bench` tables below were recorded on the pre-OpenUI-1.0 pipeline (v107, 14 docs); after migrating to the compacted 28-component OpenUI 1.0 catalog and capping context/rerank budgets, live cold 2-turn `SC-7(5)` comparison telemetry on the 17-doc / 1,775+ page NIST+AWS+Reliance corpus measured `3,843` input tokens (`$0.00031` / `5,740.2 ms` end-to-end / `1,169 ms` cross-encoder rerank on CPU Docker Compose).
  - **Retrieval Recall@5:** `100.0%` (target `≥ 85%`)
  - **Answer Accuracy (Answerable):** `96.7%` across `EN` (`100.0%`), `HI` (`83.3%`), and `BN` (`100.0%`) (target `≥ 85%`)
  - **Source Citation Accuracy:** `93.3%` (target `≥ 90%`)
  - **Unanswerable Rejection Rate:** `100.0%` (`15/15` blocked at Stage 1 at `$0.00` LLM cost, target `≥ 90%`)
  - **10-User Shared Baseline P95:** `11,175.1 ms` (`100.0%` success)
  - **Optimized Cold-Cache Concurrent P95:** `8,774.4 ms` (**21.5% E2E reduction**, **37.4% pipeline-only reduction**, `100.0%` success)
  - **Optimized Warm-Cache Concurrent P95:** `4,286.2 ms` P95 / `27.0 ms` P50 (**61.6% E2E reduction**, `$0.0238 / 1k` queries = `80.1%` cost savings vs. baseline `$0.1194 / 1k`, `100.0%` success)

---

## Repository Structure

```text
Pramana/
├── pramana             # Host CLI entrypoint (`./pramana --version|health|docs|search`)
├── backend/app/
│   ├── api/            # REST & WebSocket routers (chat_ws, chat_http, documents, sessions, voice)
│   ├── cli.py          # Terminal CLI (`pramana` banner, REST client & telemetry formatting)
│   ├── core/           # Config, asyncpg guards, Redis cache, Lua rate limiter, batcher, OTel
│   ├── ingestion/      # PDF/TXT parser, recursive chunker, contextual headers, batch ingestion
│   ├── retrieval/      # FastEmbed ONNX embedder/reranker, hybrid PG17 RRF search, contextualizer
│   ├── generation/     # LLMGateway (Bedrock/Gemini/Mock), OpenUI spec/stream, citation verifier, abstention
│   └── voice/          # EN/HI/BN language detector, lazy Whisper VAD STT, clause-streamed Edge-TTS
├── frontend/
│   ├── public/         # Favicon, PWA icons (`192`/`512`/maskable), Apple touch icon & webmanifest
│   └── src/            # Warm Paper & Ink OpenUI 1.0 workspace, Triad Aperture SVG mark & motion UI
├── infra/postgres/     # PostgreSQL 17 initialization SQL (pgvector, pg_trgm, HNSW & GIN indexes)
├── scripts/            # Deterministic 14-doc EN/HI/BN corpus generator (generate_seed_corpus.py)
├── evals/              # 45-case multilingual accuracy/recall/citation/abstention suite
├── benchmarks/         # 10-user cold vs warm concurrency harness generating docs/BENCHMARK_REPORT.md
├── tests/              # Pytest suite across functional/, regression/, and performance/
└── docs/               # ARCHITECTURE.md, DECISIONS.md, BENCHMARK_REPORT.md, brand/, diagrams/, screenshots/
```

---

## Documentation & Brand Kit

- [`DESIGN.md`](./DESIGN.md) — Visual, typographic, and motion contract
- [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) — System topology, 6-stage evidence/voice funnel, and physical database ERD
- [`docs/DECISIONS.md`](./docs/DECISIONS.md) — Architecture decision records and FinOps TCO (`pgvector` vs. OpenSearch Serverless)
- [`docs/BENCHMARK_REPORT.md`](./docs/BENCHMARK_REPORT.md) — Full 10-user P50/P95/P99 latency, batching, cache, and cost telemetry
- [`docs/POC_MEASUREMENT_REPORT.md`](./docs/POC_MEASUREMENT_REPORT.md) — 1-to-1 PoC requirements, acceptance scorecard, and deliverable checklist
- [`docs/LIMITATIONS_AND_PRODUCTION.md`](./docs/LIMITATIONS_AND_PRODUCTION.md) — CPU constraints, model licensing (`BAAI/bge-reranker-v2-m3`), and Enterprise SOC 2 / GDPR / NIST AI RMF / OWASP LLM Top 10 audit
- [`docs/brand/`](./docs/brand) — Official **Triad Aperture** SVG brand lockups (full-colour, small-size optical cut, light & reversed)

---

## License

Released under the [MIT License](./LICENSE). Copyright © 2026 Soumyajit Ghosh.
