# Pramana Performance & Concurrency Benchmark Report

**Generated:** 2026-12-15 19:27:15 UTC  
**Environment:** CPU-only Docker Compose (`aarch64 / CPU (12 cores)`)  
**Active LLM Provider:** `bedrock` (`us.amazon.nova-2-lite-v1:0`)  
**Embedding / Rerank Models:** `intfloat/multilingual-e5-small` (`halfvec(384)`) + `jinaai/jina-reranker-v2-base-multilingual`  
**Corpus Version:** `v107` (14 EN/HI/BN documents)  
**PoC Acceptance Scorecard:** See [`docs/POC_MEASUREMENT_REPORT.md`](./POC_MEASUREMENT_REPORT.md) for the complete 1-to-1 requirements, acceptance criteria, and deliverable matrix.

---

## 1. End-to-End & Pipeline-Only Latency Summary (10 Simultaneous Users)

| Benchmark Phase | Requests | Success Rate | Pipeline-Only P95 (Embed+Hybrid+Rerank) | End-to-End P50 | End-to-End P95 | End-to-End P99 | TTFT P95 | Cost / 1,000 Queries |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (Single-Stream Cold)** | 10 | 100.0% | 6645.5 ms | 6697.4 ms | 8021.4 ms | 8021.4 ms | 7677.6 ms | $0.1223 |
| **Optimized (Single-Stream Cold)** | 10 | 100.0% | 935.7 ms | 2100.9 ms | 3205.7 ms | 3205.7 ms | 2467.3 ms | $0.1005 |
| **Baseline (10-User Concurrent, Shared Baseline)** | 20 | 100.0% | 7574.0 ms | 9132.0 ms | 11175.1 ms | 12450.8 ms | 10379.5 ms | $0.1194 |
| **Optimized Cold (10-User Concurrent)** | 20 | 100.0% | 4738.8 ms | 4781.4 ms | 8774.4 ms | 8881.2 ms | 8279.7 ms | $0.1103 |
| **Optimized Warm (10-User Concurrent)** | 20 | 100.0% | 2621.7 ms | 27.0 ms | 4286.2 ms | 4346.7 ms | 3282.9 ms | $0.0238 |

---

## 2. Acceptance Gate Deltas (Compared Against Shared 10-User Baseline P95 = `11175.1 ms`)

- **Cold-Cache Pipeline-Only P95 Reduction (10 Concurrent Users):** **37.4%** (Single-Stream Isolated: **85.9%**, Target: `≥ 20.0%`)
- **Cold-Cache End-to-End P95 Reduction (10 Concurrent Users vs Shared Baseline):** **21.5%** (`8774.4 ms` vs `11175.1 ms`, Target: `≥ 20.0%`)
- **Warm-Cache End-to-End P95 Reduction (10 Concurrent Users vs Shared Baseline):** **61.6%** (`4286.2 ms` vs `11175.1 ms`, Target: `≥ 20.0%`)
- **10-User Concurrency Success Rate:** **100.0%** (Target: `≥ 99.0%`)

---

## 3. Micro-Batching (`AsyncDynamicBatcher`) & Cache Tier Distributions

| Phase | Batch Size Distribution (`batch_size: count`) | Avg Queue Wait | Cache Tier Hits |
| :--- | :--- | :---: | :--- |
| Baseline (10-User Concurrent) | `{1: 20}` | 0.00 ms | `{'miss': 20}` |
| Optimized Cold (10-User Concurrent) | `{10: 7, 20: 4, 40: 4, 50: 5}` | 59.89 ms | `{'miss': 20}` |
| Optimized Warm (10-User Concurrent) | `{1: 10, 3: 3, 10: 2, 50: 5}` | 8.18 ms | `{'tier1_exact': 10, 'miss': 7, 'tier2_semantic': 3}` |
