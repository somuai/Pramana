# Pramana Versioned Evaluation & Benchmark Report (`v267` · Post-Fix)

**Generated:** `2026-12-23 15:08:04 UTC`  
**Base Commit + Working Patch:** `63e48c2` (`main`) + Indic citation canonicalization (`backend/app/generation/openui_stream.py`) & per-document RRF diversity cap (`backend/app/retrieval/hybrid.py`)  
**Corpus:** `v267` — **17 indexed documents** (`1,810` pages, `9,025` chunks: 14 EN/HI/BN seeded docs + `wellarchitected-framework.pdf` `1,136p`, `NIST.SP.800-53r5.pdf` `492p`, `RIL-Integrated-Annual-Report-2025-26.pdf` `147p`)  
**Active Provider (Live Run):** `gemini` (`gemini-3.5-flash-lite`, because local AWS CLI session had expired)  
**Models:** `intfloat/multilingual-e5-small` (`halfvec(384)`) + `jinaai/jina-reranker-v2-base-multilingual` (ONNX CPU, `OMP_NUM_THREADS=4`, `ABSTENTION_THRESHOLD=0.45`)  
**Prior Reports Retained:**
- [`docs/BENCHMARK_REPORT_v107_bedrock.md`](./BENCHMARK_REPORT_v107_bedrock.md) (and [`docs/BENCHMARK_REPORT.md`](./BENCHMARK_REPORT.md), `v107`, 14-doc seed corpus on `bedrock` `us.amazon.nova-2-lite-v1:0`)
- [`docs/BENCHMARK_REPORT_v257_63e48c2.md`](./BENCHMARK_REPORT_v257_63e48c2.md) (`v257`, 17-doc pre-fix run on `gemini-3.5-flash-lite`)

**Raw Per-Case JSON Artifact:** [`evals/results/eval_v257_fixed_gemini.json`](../evals/results/eval_v257_fixed_gemini.json)

---

## 1. Fixes Applied Since `v257`

1. **Indic Localized Page-Marker Canonicalization (`backend/app/generation/openui_stream.py`):** Extended `_CITATION_RE` and `CitationVerifier.sanitize_text()` with `_PAGE_LABEL_PAT = r"(?:pp?\.|पृष्ठ|पृ\.|পৃষ্ঠা|পৃ\.)"` so localized Hindi/Bengali citations are verified against top-5 chunks, canonicalized to `[doc_name, p. N]`, and stripped cleanly for TTS.
2. **Per-Document RRF Diversity Cap (`backend/app/retrieval/hybrid.py`):** Added `max_per_doc: int | None = None` with overflow backfill to `reciprocal_rank_fusion()` (`per_doc_cap = 3` on multi-doc/unfiltered queries), and widened `optimized` `rerank_cap` from `10 → 12` (and `14 → 16` for multi-needle queries) so 1,000+ page reference PDFs (`wellarchitected-framework.pdf`) do not crowd out concise internal policies.
3. **Regression Tests Added:**
   - `test_indic_localized_page_markers_verified_and_stripped_for_tts` in [`tests/regression/test_abstention_and_citation_guards.py`](../tests/regression/test_abstention_and_citation_guards.py)
   - `test_rrf_per_doc_diversity_cap_prevents_large_pdf_crowding` in [`tests/regression/test_milestone2_retrieval_and_cache.py`](../tests/regression/test_milestone2_retrieval_and_cache.py)

---

## 2. Reproducible Commands

```bash
# 1. Start the 4-container stack
docker compose up -d --wait

# 2. Run deployment-readiness, isolation, and regression tests (23 tests)
docker compose exec -T backend pytest -v --tb=short \
  tests/regression/test_abstention_and_citation_guards.py \
  tests/regression/test_milestone2_retrieval_and_cache.py \
  tests/functional/test_deployment_and_isolation.py

# 3. Run the 45-case multilingual evaluation
docker compose exec -T backend python -m evals.run_evals \
  --provider auto \
  --verbose \
  --no-assert \
  --output-json /app/evals/results/eval_v257_fixed_gemini.json

# 4. Run the historical 10-user concurrency benchmark (reproduces BENCHMARK_REPORT.md)
docker compose exec -T backend python -m benchmarks.run_benchmarks --users 10 --provider auto
```

---

## 3. Three-Way Comparison: `v107` (Bedrock) vs. `v257` (Pre-Fix) vs. `v267` (Post-Fix)

| Metric | Target | `v107` (14 docs, Bedrock Nova 2 Lite) | `v257` (17 docs, Pre-Fix Gemini) | `v267` (17 docs, Post-Fix Gemini) | `v257 → v267` Delta |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Retrieval Recall@5** | `≥ 85%` | `100.0%` (`30/30`) | `93.33%` (`28/30`) | **`100.0%`** (`30/30`) | **`+6.67%`** |
| **Answer Accuracy (answerable)** | `≥ 85%` | `96.67%` (`29/30`) | `93.33%` (`28/30`) | **`96.67%`** (`29/30`) | **`+3.34%`** |
| **Source Citation Accuracy** | `≥ 90%` | `93.33%` (`28/30`) | `86.67%` (`26/30`) | **`100.0%`** (`30/30`) | **`+13.33%`** |
| **Unanswerable Rejection Rate** | `≥ 90%` | `100.0%` (`15/15` Stage-1) | `100.0%` (`15/15` Stage-1) | **`100.0%`** (`15/15` Stage-1) | `0.0%` (`$0.00` LLM spend) |
| **Answerable Rerank Score** | — | `min 0.5658 · med 0.8178 · max 0.9445` | `min 0.2398 · med 0.8149 · max 0.9445` | **`min 0.5658 · med 0.8178 · max 0.9445`** | Floor restored (`+0.3260`) |
| **Unanswerable Rerank Score** | — | `min 0.0238 · med 0.0838 · max 0.4022` | `min 0.0250 · med 0.0813 · max 0.2632` | **`min 0.0250 · med 0.0813 · max 0.2632`** | `0.3026` clean margin |

All four acceptance gates clear on the 17-document (`1,810`-page) corpus, with **zero unsupported answers** and **zero stripped citations** on the verified cases.

---

## 4. Per-Language Evaluation Breakdown (`v267`, `gemini-3.5-flash-lite`)

| Language | Answerable (`n`) | Recall@5 | Answer Accuracy | Citation Accuracy | Unanswerable (`n`) | Rejection Rate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **English (`en`)** | 18 | **100.0%** (`18/18`) | **94.44%** (`17/18`) | **100.0%** (`18/18`) | 5 | **100.0%** (`5/5` Stage-1) |
| **Hindi (`hi`)** | 6 | **100.0%** (`6/6`) | **100.0%** (`6/6`) | **100.0%** (`6/6`) | 5 | **100.0%** (`5/5` Stage-1) |
| **Bengali (`bn`)** | 6 | **100.0%** (`6/6`) | **100.0%** (`6/6`) | **100.0%** (`6/6`) | 5 | **100.0%** (`5/5` Stage-1) |
| **All Languages** | **30** | **100.0%** (`30/30`) | **96.67%** (`29/30`) | **100.0%** (`30/30`) | **15** | **100.0%** (`15/15` Stage-1) |

### Verification of All Four `v257` Failures
| Case ID | Lang | `v257` Result | `v267` Result | Top Rerank Score | Verified Citation |
| :--- | :---: | :--- | :--- | :---: | :--- |
| **`en_07`** | `en` | Miss (crowded out, `0.2462`) | **Pass** (`recall=True, ans=True, cite=True`) | `0.8170` | `03_cloud_finops_governance.pdf, p. 1` |
| **`en_17`** | `en` | Miss (crowded out, `0.2398`) | **Pass** (`recall=True, ans=True, cite=True`) | `0.7836` | `09_production_change_management_sop.txt, p. 2` |
| **`hi_03`** | `hi` | Cite fail (`पृष्ठ 2`) | **Pass** (`recall=True, ans=True, cite=True`) | `0.8112` | `11_karmachari_avkash_vyay_niti.pdf, p. 2` |
| **`hi_04`** | `hi` | Cite fail (`पृ. 2`) | **Pass** (`recall=True, ans=True, cite=True`) | `0.6927` | `11_karmachari_avkash_vyay_niti.pdf, p. 2` |

---

## 5. Sole Remaining Miss Analysis (`en_01`)

| Case ID | Lang | Recall@5 | Cite OK | Ans OK | Top Score | Missing Substring | Root Cause |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| **`en_01`** | `en` | `True` | `True` | `False` | `0.6541` | `"2-hour"` | **Strict substring-format false negative** (not a retrieval or hallucination error) |

Verbatim facts returned by `gemini-3.5-flash-lite` on `en_01`:
- Verdict callout: *"Standard SSO sessions expire after 8 hours or 60 minutes of inactivity, whereas privileged administrative sessions are capped at **2 hours** with mandatory hardware-backed MFA `[01_infosec_access_control_policy.pdf, p. 1]`."*
- KPI card: `"Privileged Admin"` → **`"2 Hours"`** (`"Strict cap"`)
- Verified citation: `01_infosec_access_control_policy.pdf, p. 1` (`stripped_citations: []`)
- Latency / cost: `11,794.82 ms` total (`retrieval_ms: 1131.22`, `rerank_ms: 1080.70`, `ttft_ms: 8475.43`), `4,450` in / `551` out, `$0.0006654`.

The evaluator requires the exact hyphenated substring `"2-hour"`; the model answered `"2 hours"` / `"2 Hours"`, which is factually accurate and grounded. The eval dataset was intentionally **not** loosened so the raw `96.67%` score remains strictly comparable with `v107` and `v257`.

---

## 6. Latency & Cost Summary

### 6.1 `v267` 45-Case Cold Evaluation (`gemini-3.5-flash-lite`)

| Metric | `v257` P50 | `v257` P95 | `v267` P50 | `v267` P95 |
| :--- | :---: | :---: | :---: | :---: |
| **End-to-End Latency (`total_ms`)** | `9,370.54 ms` | `15,329.62 ms` | `9,823.44 ms` | `21,141.61 ms` |
| **Retrieval (`retrieval_ms`)** | `957.48 ms` | `1,323.77 ms` | `960.98 ms` | `1,174.73 ms` |
| **Cross-Encoder Rerank (`rerank_ms`)** | `974.32 ms` | `1,116.81 ms` | `952.95 ms` | `1,087.01 ms` |
| **TTFT (`ttft_ms`)** | `5,851.66 ms` | `10,157.30 ms` | `5,831.01 ms` | `12,661.35 ms` |

- **Note on `v267` end-to-end P95:** Pipeline latency (`retrieval_ms` and `rerank_ms`) remained flat or slightly faster (`rerank_p95`: `1,116.81 → 1,087.01 ms`, `retrieval_p95`: `1,323.77 → 1,174.73 ms`) despite widening `rerank_cap` from `10 → 12`. The `total_p95` increase (`15.3s → 21.1s`) reflects external Gemini API TTFT tail variance plus the two previously abstained queries (`en_07`, `en_17`) now performing live LLM generation (`30` LLM calls vs. `28`).
- **Total Tokens (45 queries: 30 LLM calls + 15 `$0.00` Stage-1 abstentions):** `135,207` input / `15,391` output
- **Total Run Cost:** **`$0.019677`** (`$0.4373` per 1,000 mixed cold queries)

### 6.2 Retained Historical 10-User Concurrency Benchmark (`v107`, `us.amazon.nova-2-lite-v1:0`)

Full table preserved verbatim in [`docs/BENCHMARK_REPORT_v107_bedrock.md`](./BENCHMARK_REPORT_v107_bedrock.md):
- Shared 10-user Baseline P95: `11,175.1 ms` (`$0.1194 / 1k`)
- Optimized Cold 10-user P95: `8,774.4 ms` (**`-21.5%`** E2E, **`-37.4%`** pipeline-only, `$0.1103 / 1k`)
- Optimized Warm 10-user P95: `4,286.2 ms` (**`-61.6%`** E2E, **`$0.0238 / 1k`** = **`80.1%` cost savings**)

---

## 7. Automated Verification Summary

- **`pytest -v --tb=short tests/regression/test_abstention_and_citation_guards.py tests/regression/test_milestone2_retrieval_and_cache.py tests/functional/test_deployment_and_isolation.py`:** **`23 passed, 1 warning in 128.48s`**
  - Covers deployment readiness, zero hardcoded secrets, document access validation & revocation, scope/model cache-key isolation, live dual-tenant (`19-day` vs `73-day`) isolation, live upload → prime → Tier-1 → delete → abstention invalidation, `documents.tenant_id` / RLS PoC gap tracking, Indic localized page-marker verification & TTS stripping, and RRF per-document diversity cap.
- **Note on Container Runtime State:** Because local Docker Desktop hit a disk-full build error during the initial rebuild (subsequently resolved by reclaiming ~28.7 GB), `backend/app/generation/openui_stream.py` and `backend/app/retrieval/hybrid.py` were applied into the running `pramana-backend` container via `docker cp` and restarted prior to running all `23` tests and the `45`-case eval. Rebuilding with `docker compose up -d --build backend` bakes the exact same committed files into the image.

---

## 8. Live Visual Verification (`docs/screenshots/`)

Captured from the live `http://localhost` workspace (`1440×900`, `v267`, **17 indexed documents**, `gemini · gemini-3.5-flash-lite`) with **`0` console errors** and **`0` failed HTTP requests**, including tightened vertical KPI card alignment (`frontend/src/index.css`):

| Check | Screenshot | What It Proves |
| :--- | :--- | :--- |
| **RRF Diversity Cap (`en_07`)** | [`v267_en07_rrf_diversity.png`](./screenshots/v267_en07_rrf_diversity.png) | `Cloud FinOps Governance p. 1` highlighted **#1** (`RRF 0.0189 · 0.817`) ahead of `AWS Well-Architected Framework p. 1030` (`0.246`); `$350 / mo` & `$320 / mo` KPI cards aligned cleanly (`19 ms`, Tier-1 cache). |
| **Indic Citations (`hi_03`)** | [`v267_hi03_indic_citations.png`](./screenshots/v267_hi03_indic_citations.png) | Canonical clickable `स्रोत देखें p. 2` + Source `#1` `कर्मचारी अवकाश एवं व्यय नीति p. 2` (`RRF 0.0189 · 0.811`); `₹3,500` & `₹1,500` verified (`4 ms`, Tier-1 cache). |
| **Live Telemetry (`hi_03`)** | [`v267_hi03_telemetry.png`](./screenshots/v267_hi03_telemetry.png) | `v267 · HI`, `gemini · gemini-3.5-flash-lite · auto_only_gemini`, `Optimized · Tier-1 Exact`, `3.6 ms` total, `$0.0000`. |
| **Stage-1 Abstention (`$0.00`)** | [`v267_stage1_abstention_mars.png`](./screenshots/v267_stage1_abstention_mars.png) | Standalone amber `Insufficient Verified Evidence` callout, **`Batch Size: 12`** confirming widened `rerank_cap=12`, `0 / 0` tokens, `$0.0000`. |
