# Pramana — Enterprise Multilingual Hybrid RAG & Generative UI Assistant

**Pramana** is a production-grade Enterprise AI Knowledge Assistant featuring **PostgreSQL 17 (`pgvector` `halfvec(384)` HNSW + `'simple'`/`pg_trgm` Indic search)**, **ONNX CPU dynamic micro-batching**, **corpus-versioned two-tier Redis caching**, **two-stage hallucination control**, **single-pass OpenUI Lang streaming**, and **multilingual voice (English, Hindi, Bengali)**—bootable on a CPU-only laptop via a single `docker compose up --build`.

![Pramana Workspace](./docs/screenshots/pramana_workspace_1440.png)

---

## Key Capabilities

- **Multilingual Hybrid RAG (`EN` / `HI` / `BN`):** Concurrent dense `halfvec(384)` HNSW + `'simple'` FTS + `pg_trgm` trigram retrieval fused via RRF ($k=60$) and reranked by `jinaai/jina-reranker-v2-base-multilingual` (ONNX CPU). Filtered queries run `SET LOCAL hnsw.iterative_scan = relaxed_order;` inside PostgreSQL transactions, and startup fails fast if `chunks.embedding` dimensions mismatch.
- **Latency & Concurrency Engineering:** `AsyncDynamicBatcher` (`EMBED_MAX_BATCH_SIZE=16`, `RERANK_MAX_BATCH_SIZE=64`, `MAX_WAIT_MS=15`) + Two-Tier Redis Cache (`v{corpus_version}:{lang}:` exact pre-embed + `>= 0.96` semantic post-embed) with atomic `corpus_version++` invalidation on document upload/delete.
- **Two-Stage Grounding & Enterprise `LLMGateway`:**
  - **Stage 1:** Pre-LLM cross-encoder abstention gate (`ABSTENTION_THRESHOLD=0.45`) short-circuiting unanswerable queries at `$0.00`.
  - **Stage 2:** Single-pass OpenUI Lang streaming (`AnswerProse`, `ComparisonTable`, `MetricGrid`, `PolicyChecklist`, `AbstentionCallout`) + inline `[doc_name, p. X]` verification stripping fabricated citations.
  - **Providers:** `bedrock` (`us.amazon.nova-2-lite-v1:0` over IAM/PrivateLink), `gemini` (`gemini-3.5-flash-lite` via `google-genai >= 3.8.0` Interactions API + `gemini-4-hydrogen` eval judge), and `mock` (`LLM_PROVIDER=auto` selects `bedrock -> gemini -> mock`, failing fast if an explicit cloud provider lacks credentials).
- **Parallel Multilingual Voice:** Lazy-loaded `faster-whisper` (`small`, `int8`, Silero VAD with direct PyAV float32 resampling; `PRELOAD_STT=false`) + parallel clause-boundary `edge-tts` (`en-IN-NeerjaNeural`, `hi-IN-SwaraNeural`, `bn-IN-TanishaaNeural`) over `/ws/chat` with instant `barge_in` cancellation.
- **Multi-Turn Chat History & Query Rewriting:** Persistent PostgreSQL `chat_sessions` + `chat_messages` with history-aware standalone query contextualization (`backend/app/retrieval/contextualizer.py`) and recent-chats rail (`Recent Chats`)—never leaking prior assistant prose as factual evidence.
- **Full In-App PDF/TXT Reader & 300+ Page Needle Retrieval:** Inline document streaming (`GET /api/documents/{id}/file`) powering slide-over `#page=N` PDF inspection, `batch_size=64` vectorized ingestion, exact policy/control-ID needle lexical boosting (`AC-2(1)`, `SC-7(4)`, `SEC01-BP01`), `chunk_index ± 1` sibling context expansion, and needle-safe Tier-2 semantic cache bypassing (tested on 1,775 real pages: `wellarchitected-framework.pdf` `1,136p`, `NIST.SP.800-53r5.pdf` `492p`, `RIL-Integrated-Annual-Report-2025-26.pdf` `147p`).

---

## Quickstart (CPU-Only Laptop)

```bash
cp .env.example .env   # Optional: add GEMINI_API_KEY or AWS credentials
docker compose up --build -d
```

Open **http://localhost:80** in your browser. On first boot (`AUTO_SEED_CORPUS=true`), all 14 seeded EN/HI/BN enterprise documents in `data/corpus/` are automatically indexed with SHA-256 idempotency.

---

## Verification, Evals & Benchmarks

```bash
# Run >= 22 pytest suite (functional, regression, 10-user performance gates)
make test

# Run 45-case multilingual evaluation suite (EN/HI/BN + unanswerables)
make eval

# Run 10-user concurrency & latency benchmark (updates docs/BENCHMARK_REPORT.md)
make bench
```

- **Light Editorial OpenUI 1.0 + VantaUI Workspace (`DESIGN.md`):** 3-pane Warm Paper & Ink interface (`#FFFFFF` reading canvas, `#F7F6F3` stone rails, `rgba(24,24,27,0.08)` hairlines, `#1D4ED8` Deep Cobalt focus/citation accent) built with `Newsreader` headlines, `Inter Variable` (`510` + `cv01`/`ss03`), `Plus Jakarta Sans` prose, `JetBrains Mono` (`tnum`) telemetry, OpenUI `<ThemeProvider mode="light">` + `@openuidev/react-lang`, VantaUI free-tier `@base-ui/react` components (`ExpandBadge`, `Collapsible`, gliding `VantaTabs`), `motion/react` trace drawers, GSAP ingestion/waterfall/spotlight timelines, `<NumberFlow />` counters, and `@formkit/auto-animate`.
- **Verified Live Cloud Evaluation & Concurrency Gate (`active_llm_provider=bedrock`, `us.amazon.nova-2-lite-v1:0` with `nova-micro` burst spillover):**
  - `make test`: **35 / 35 pytest passed** (functional, regression, history/PDF/needle, 10-user performance)
  - `make eval` (45 EN/HI/BN cases): **100.0% Recall@5**, **93.3% Citation Accuracy**, **96.7% Answer Accuracy (`EN: 100.0%`, `HI: 83.3%`, `BN: 100.0%`)**, **100.0% Unanswerable Rejection (`15/15` Stage-1 `$0.00`)**
  - `make bench` (10 simultaneous users vs shared baseline `11175.1 ms` P95): **21.5% Cold-Cache Concurrent E2E P95 Reduction** (`8774.4 ms`, `37.4%` pipeline-only, `100.0%` success), **61.6% Warm-Cache Concurrent E2E P95 Reduction** (`4286.2 ms` P95 / `27.0 ms` P50, `$0.0238 / 1k` queries = `80.1%` cost savings, `100.0%` success), **85.9% Single-Stream Isolated Pipeline Reduction** (`935.7 ms` vs `6645.5 ms`)

### Documentation
- [Visual Design & Motion Contract (`DESIGN.md`)](./DESIGN.md)
- [System Architecture & Diagrams](./docs/ARCHITECTURE.md)
- [Architecture Decision Records & FinOps TCO](./docs/DECISIONS.md)
- [Benchmark Report](./docs/BENCHMARK_REPORT.md)
- [Limitations & Production Readiness](./docs/LIMITATIONS_AND_PRODUCTION.md)
