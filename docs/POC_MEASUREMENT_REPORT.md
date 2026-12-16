# InnoFissionAI PoC Measurement & Acceptance Scorecard

**Project:** Pramana — Enterprise AI Knowledge Assistant with RAG & Performance Benchmarking (`v1.0.0`)  
**Brief Reference:** *POC details for L1 discussion* (InnoFissionAI — Sayantan Choudhury & Subhajit Ganguly, AI/ML Lead)  
**Environment:** CPU-only Docker Compose (`postgres` 17 + `pgvector`/`pg_trgm`, `redis` 7, FastAPI `backend`, Vite/Nginx `frontend`)  
**Companion Telemetry Report:** [`docs/BENCHMARK_REPORT.md`](./BENCHMARK_REPORT.md)

---

## 1. Acceptance Criteria Measurement Scorecard

| Acceptance Parameter | Required Target | Measured Result | Verification Source & Notes |
| :--- | :---: | :---: | :--- |
| **Answer accuracy (answerable)** | `≥ 85%` | **96.7%** (`EN 100.0%`, `HI 83.3%`, `BN 100.0%`) | 45-case `evals/run_evals.py` on `v107` Bedrock (`us.amazon.nova-2-lite-v1:0`); see note below on `v229` |
| **Retrieval Recall@5** | `≥ 85%` | **100.0%** | 30/30 answerable queries retrieved expected `(doc_name, page_number)` in top-5 (`v107`) |
| **Correct source citations** | `≥ 90%` | **93.3%** | Inline `[doc_name, p. X]` verified against top-5 evidence by `CitationVerifier`; zero fabricated leaks |
| **Unanswerable rejection rate** | `≥ 90%` | **100.0%** (`15/15`) | Stage-1 cross-encoder gate (`ABSTENTION_THRESHOLD=0.45`) blocked all 15 unanswerable/adversarial queries at `$0.00` LLM spend |
| **Concurrent users** | `10` | **10 simultaneous users** | Verified in `benchmarks/run_benchmarks.py` and `tests/performance/test_performance_gates.py` |
| **Successful requests under load** | `≥ 99%` | **100.0%** (`20/20` baseline, `20/20` cold, `20/20` warm) | Zero HTTP/timeout errors across all 10-user concurrent runs |
| **Latency improvement vs. baseline** | `≥ 20%` | **21.5%** cold E2E · **61.6%** warm E2E · **37.4%** cold pipeline | Shared 10-user baseline P95 `11,175.1 ms` vs. `8,774.4 ms` cold & `4,286.2 ms` warm (`85.9%` isolated pipeline gain) |
| **Automated test cases** | `≥ 15` | **58 passed** | `make test` (`pytest -v`) passed `58/58` across functional, regression, and performance suites on `v229` (`10c1e67`) |
| **Deployment** | Single-command | `docker compose up --build -d` | 4 healthy containers (`pramana-postgres`, `pramana-redis`, `pramana-backend`, `pramana-frontend`) |

> **Measurement Currency Note:**
> - **Full 45-case `evals` & 10-user `benchmarks` rows above** were recorded on the `v107` 14-document seed corpus running `us.amazon.nova-2-lite-v1:0` (captured in [`docs/BENCHMARK_REPORT.md`](./BENCHMARK_REPORT.md)).
> - **Current build (`v229`, commit `10c1e67`)** expands the workspace to **17 indexed documents** (adding 3 real multi-hundred-page enterprise PDFs totaling `1,775` pages: `wellarchitected-framework.pdf` `1,136p`, `NIST.SP.800-53r5.pdf` `492p`, `RIL-Integrated-Annual-Report-2025-26.pdf` `147p`), upgrades output streaming to OpenUI 1.0, adds persistent chat sessions + PDF viewer + Lua rate limiter + `./pramana` CLI, and passes all **`58/58` `pytest` tests** live. On a `v229` live `make eval` check against `gemini-3.5-flash-lite`, `[en_01]` recalled `01_infosec_access_control_policy.pdf` p.1 (`top_score=0.654`) with accurate citations before `[en_02]` encountered an upstream `503` Gemini API high-demand spike (`service_unavailable`). Live single-turn cold telemetry on `v229` `SC-7(5)` measured `3,843` input tokens (`$0.00031`, `5,740.2 ms` E2E).

---

## 2. Mandatory Features Verification Matrix

| Mandatory Requirement | Implemented Design & Behavior | Code / Verification Proof |
| :--- | :--- | :--- |
| **Document ingestion (`10–20` PDF/TXT)** | Multipart upload, PDF/TXT parsing preserving 1-indexed pages & headings, repeated header/footer stripping, recursive chunking, contextual headers, SHA-256 deduplication, encrypted/scanned PDF guards (`400`/`422`), plus `14` seeded docs (`EN`/`HI`/`BN`) and `3` enterprise PDFs (`17` live docs) | `backend/app/ingestion/parser.py`, `service.py`, `scripts/generate_seed_corpus.py`, `data/corpus/` |
| **Vector database (`PostgreSQL + pgvector`)** | `pgvector/pgvector:pg17` with `halfvec(384)` HNSW (`m=16, ef_construction=64`), startup dimension verification (`384d`), and transactional `SET LOCAL hnsw.iterative_scan = relaxed_order;` on filtered scans | `infra/postgres/init.sql`, `backend/app/core/db.py`, `backend/app/retrieval/hybrid.py` |
| **Hybrid search** | Concurrent `asyncpg` dense cosine HNSW (`top-25`) + PostgreSQL `'simple'` FTS `tsvector` + `GIN (content gin_trgm_ops)` (`top-25`) fused with RRF (`k=60`) and exact code-needle lexical boosting | `backend/app/retrieval/hybrid.py` |
| **Re-ranking** | ONNX CPU `jinaai/jina-reranker-v2-base-multilingual` (sigmoid-normalized logits, `0.50x–0.60x` errata/withdrawn-stub downranking, same-page `chunk_index ± 1` sibling expansion, Apache-2.0 `BAAI/bge-reranker-v2-m3` drop-in option) | `backend/app/retrieval/reranker.py`, `hybrid.py`, `docs/DECISIONS.md` (ADR-002) |
| **Context-aware AI assistant** | PostgreSQL `chat_sessions` / `chat_messages` persistence, strictly-prior-turn `contextualizer.py` rewriting (guarding duplicate turns & control-title bleed), clarification triage, and `LLMGateway` (`Bedrock Nova 2` / `Gemini 3.5` / `Mock`) | `backend/app/core/sessions.py`, `retrieval/contextualizer.py`, `generation/llm_gateway.py` |
| **Source citation (`doc + page/section`)** | Chunks carry `[SOURCE i \| Doc: ... \| Page: ... \| Section: ...]`; UI & CLI emit clickable `[doc_name, p. X]` citations opening exact `#page=N` inside the inline PDF reader and highlighting retrieval scores | `backend/app/generation/openui_stream.py`, `frontend/src/components/DocumentViewerDrawer.tsx` |
| **Hallucination control** | Stage-1 Pre-LLM reranker abstention (`< 0.45`, `$0.00`) + Stage-2 `CitationVerifier` verifying every `[doc_name, p. X]` against top-5 evidence and stripping unverified brackets | `backend/app/generation/abstention.py`, `openui_stream.py`, `tests/regression/test_abstention_and_citation_guards.py` |
| **Real-time WebSocket streaming** | `/ws/chat` streams `stage`, `citations`, `ui_delta` (single-pass OpenUI Lang), `audio_chunk`, `done`, `ping` heartbeat (`35s`), and immediate `barge_in` cancellation | `backend/app/api/chat_ws.py`, `frontend/src/hooks/useChatWebSocket.ts` |
| **Concurrency (`≥ 10` users) & Optimization (`≥ 20%`)** | Shared 10-user benchmark + `baseline` vs `optimized` toggle (`pipeline_mode`) proving `21.5%` cold E2E, `37.4%` cold pipeline, and `61.6%` warm E2E P95 latency improvements | `benchmarks/run_benchmarks.py`, `docs/BENCHMARK_REPORT.md` |
| **Docker Compose** | Single `docker compose up --build -d` orchestration with service healthchecks, ONNX weight pre-warming at image build, and zero hardcoded secrets | `docker-compose.yml`, `Makefile`, `.env.example`, `backend/Dockerfile` |
| **Automated testing** | **`58` `pytest` tests** organized into `functional/`, `regression/`, and `performance/` tiers (far exceeding the 15-test minimum) | `tests/functional/`, `tests/regression/`, `tests/performance/` |

---

## 3. Additional Requested Features Verification Matrix

| Additional Feature | Implementation Details | Code / Metrics Proof |
| :--- | :--- | :--- |
| **Speech-to-Text & Text-to-Speech** | Lazy-loaded `faster-whisper` (`small`, `int8`, Silero VAD + PyAV float32 decode, phantom-silence filtering) + concurrent clause-boundary `edge-tts` (`en-IN-NeerjaNeural`, `hi-IN-SwaraNeural`, `bn-IN-TanishaaNeural`) streaming over `/ws/chat` with `barge_in` abort | `backend/app/voice/stt.py`, `tts.py`, `api/voice.py`, `tests/functional/test_voice_stt_tts.py` |
| **English, Hindi & Bengali support** | `'simple'` FTS + `pg_trgm` (zero `'english'` stemmer corruption), `NFC` Unicode normalization, script + Hinglish/Banglish + explicit target language switch detection (`lang.py`), and EN/HI/BN abstention/clarification responses | `backend/app/voice/lang.py`, `tests/regression/test_conversational_and_voice_edge_cases.py` |
| **Dynamic batching** | `AsyncDynamicBatcher` coalescing concurrent requests (`EMBED_MAX_BATCH_SIZE=16`, `RERANK_MAX_BATCH_SIZE=64`, `MAX_WAIT_MS=15`) with live `batch_size` and `queue_wait_ms` telemetry | `backend/app/core/batcher.py`, `tests/performance/test_performance_gates.py` |
| **Response caching & cost optimization** | Redis 7 keys namespaced by atomic Postgres `v{corpus_version}:{lang}:` — Tier-1 SHA-256 exact pre-embed (`~3 ms`, `$0.00`), Tier-2 semantic (`≥ 0.98`) with identifier/comparative guard (`SC-7(4)` ≠ `SC-7(5)`), reducing warm 10-user spend from `$0.1194` to **`$0.0238 / 1k` queries (`80.1%` cost savings)** | `backend/app/core/cache.py`, `docs/BENCHMARK_REPORT.md` |

---

## 4. Requested Deliverables Checklist

| Deliverable Requested in Brief | Repository Location |
| :--- | :--- |
| **GitHub repository with source & commit history** | `https://github.com/somuai/Pramana` (`main`) |
| **README with install & execution instructions** | [`README.md`](../README.md) & [`pramana` CLI](../pramana) |
| **System architecture diagrams** | [`docs/ARCHITECTURE.md`](./ARCHITECTURE.md) + [`docs/diagrams/`](./diagrams/) |
| **Docker Compose & env template** | [`docker-compose.yml`](../docker-compose.yml) & [`.env.example`](../.env.example) |
| **Evaluation dataset & automated test scripts** | [`evals/eval_dataset.json`](../evals/eval_dataset.json), [`evals/run_evals.py`](../evals/run_evals.py), [`tests/`](../tests/) |
| **Baseline vs. optimized benchmark report** | [`docs/BENCHMARK_REPORT.md`](./BENCHMARK_REPORT.md) + this PoC Measurement Report |
| **Working application demo** | Web workspace (`http://localhost:80`), [`docs/screenshots/pramana_workspace_1440.png`](./screenshots/pramana_workspace_1440.png), & `./pramana` CLI |
| **Known limitations & production roadmap** | [`docs/LIMITATIONS_AND_PRODUCTION.md`](./LIMITATIONS_AND_PRODUCTION.md) & [`docs/DECISIONS.md`](./DECISIONS.md) |
