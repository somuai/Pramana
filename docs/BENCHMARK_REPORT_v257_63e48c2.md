# Pramana Versioned Evaluation & Benchmark Report (`v257` · Commit `63e48c2`)

**Generated:** `2026-12-23 14:09:10 UTC`  
**Build Audited:** `63e48c2` (`main`)  
**Corpus:** `v257` — **17 indexed documents** (`1,810` pages, `9,025` chunks: 14 EN/HI/BN seeded docs + `wellarchitected-framework.pdf` `1,136p`, `NIST.SP.800-53r5.pdf` `492p`, `RIL-Integrated-Annual-Report-2025-26.pdf` `147p`)  
**Active Provider (Live Run):** `gemini` (`gemini-3.5-flash-lite`, because local AWS CLI session had expired)  
**Models:** `intfloat/multilingual-e5-small` (`halfvec(384)`) + `jinaai/jina-reranker-v2-base-multilingual` (ONNX CPU, `OMP_NUM_THREADS=4`, `ABSTENTION_THRESHOLD=0.45`)  
**Historical Benchmark Retained:** [`docs/BENCHMARK_REPORT_v107_bedrock.md`](./BENCHMARK_REPORT_v107_bedrock.md) (and [`docs/BENCHMARK_REPORT.md`](./BENCHMARK_REPORT.md), `v107`, 14-doc seed corpus on `bedrock` `us.amazon.nova-2-lite-v1:0`)  
**Raw Per-Case JSON Artifact:** [`evals/results/eval_v253_63e48c2_gemini.json`](../evals/results/eval_v253_63e48c2_gemini.json)

---

## 1. Reproducible Commands

```bash
# 1. Start the 4-container stack
docker compose up -d --wait

# 2. Run deployment-readiness, scope/tenant-isolation, document-access, and cache-invalidation tests
docker compose exec -T backend pytest -v --tb=short tests/functional/test_deployment_and_isolation.py

# 3. Run the 45-case multilingual evaluation (records per-language metrics, latency, cost, and verbatim failures)
docker compose exec -T backend python -m evals.run_evals \
  --provider auto \
  --verbose \
  --no-assert \
  --output-json /app/evals/results/eval_v253_63e48c2_gemini.json

# 4. Run the historical 10-user concurrency benchmark (reproduces BENCHMARK_REPORT.md)
docker compose exec -T backend python -m benchmarks.run_benchmarks --users 10 --provider auto
```

---

## 2. Historical (`v107` 14-Doc) vs. Latest (`v257` 17-Doc) Comparison

| Metric | Target | Historical (`v107`, 14 docs, Bedrock Nova 2 Lite) | Latest (`v257`, 17 docs / `1,810p`, Gemini 3.5 Flash-Lite) | Delta |
| :--- | :---: | :---: | :---: | :---: |
| **Retrieval Recall@5** | `≥ 85%` | `100.0%` (`30/30`) | **`93.33%`** (`28/30`) | `-6.67%` (2 large-PDF crowding misses) |
| **Answer Accuracy (answerable)** | `≥ 85%` | `96.67%` (`29/30`) | **`93.33%`** (`28/30`) | `-3.34%` (HI rose `83.3% → 100.0%`) |
| **Source Citation Accuracy** | `≥ 90%` | `93.33%` (`28/30`) | **`86.67%`** (`26/30`) | `-6.66%` (2 EN crowding + 2 HI `पृ.`/`पृष्ठ`) |
| **Unanswerable Rejection Rate** | `≥ 90%` | `100.0%` (`15/15` Stage-1) | **`100.0%`** (`15/15` Stage-1) | `0.0%` (`$0.00` LLM spend) |
| **Answerable Rerank Score** | — | `min 0.5658 · med 0.8178 · max 0.9445` | `min 0.2398 · med 0.8149 · max 0.9445` | Min dropped on crowded `en_07`/`en_17` |
| **Unanswerable Rerank Score** | — | `min 0.0238 · med 0.0838 · max 0.4022` | `min 0.0250 · med 0.0813 · max 0.2632` | Clean separation vs non-crowded queries |

> **Why Citation Accuracy Dropped Below 90% on `v257`:**
> This run exposes **two concrete, fixable engineering defects** that the smaller 14-document corpus hid: (1) localized Hindi page markers (`पृ.`, `पृष्ठ`) bypass `CitationVerifier`'s ASCII `p.`/`pp.` regex, and (2) `optimized` mode's `rerank_cap=10` RRF shortlist gets dominated by 2,759 chunks from `wellarchitected-framework.pdf` on AWS/deployment-adjacent English policy queries (`en_07`, `en_17`).

---

## 3. Per-Language Evaluation Breakdown (`v257`, `gemini-3.5-flash-lite`)

| Language | Answerable (`n`) | Recall@5 | Answer Accuracy | Citation Accuracy | Unanswerable (`n`) | Rejection Rate |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **English (`en`)** | 18 | **88.89%** (`16/18`) | **88.89%** (`16/18`) | **88.89%** (`16/18`) | 5 | **100.0%** (`5/5` Stage-1) |
| **Hindi (`hi`)** | 6 | **100.0%** (`6/6`) | **100.0%** (`6/6`) | **66.67%** (`4/6`) | 5 | **100.0%** (`5/5` Stage-1) |
| **Bengali (`bn`)** | 6 | **100.0%** (`6/6`) | **100.0%** (`6/6`) | **100.0%** (`6/6`) | 5 | **100.0%** (`5/5` Stage-1) |
| **All Languages** | **30** | **93.33%** (`28/30`) | **93.33%** (`28/30`) | **86.67%** (`26/30`) | **15** | **100.0%** (`15/15` Stage-1) |

- **Unsupported Answers:** `0` out of `15` unanswerable/adversarial queries leaked past Stage-1 abstention (`ABSTENTION_THRESHOLD=0.45`). Every rejection cost `$0.0000` and `0` LLM tokens (`15/15` Stage-1, `0` Stage-2).

---

## 4. Exact Failure Case Post-Mortems (`v257`)

| Case ID | Lang | Recall@5 | Ans OK | Cite OK | Top Score | Expected Source | Root Cause (Verified from Raw JSON) |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- |
| **`en_07`** | `en` | `False` | `False` | `False` (abstained) | `0.2462` | `03_cloud_finops_governance.pdf` p. 1 | **Large-PDF RRF crowding:** All top-5 chunks came from `wellarchitected-framework.pdf` (`p. 1030, 1009, 950, 1032, 1098`). The 3-page internal FinOps PDF never entered `rerank_cap=10`. Stage-1 rightly abstained at `0.2462 < 0.45` (`$0.00`). |
| **`en_17`** | `en` | `False` | `False` | `False` (abstained) | `0.2398` | `09_production_change_management_sop.txt` p. 2 | **Large-PDF RRF crowding:** All top-5 chunks came from `wellarchitected-framework.pdf` (`p. 324, 572, 330, 337, 338`). The 2-page change-management SOP never entered `rerank_cap=10`. Stage-1 rightly abstained at `0.2398 < 0.45` (`$0.00`). |
| **`hi_03`** | `hi` | `True` | `True` | `False` | `0.8112` | `11_karmachari_avkash_vyay_niti.pdf` p. 2 | **Localized page-marker regex gap:** Answer contained all required facts (`3,500`, `1,500`) and cited **`[11_karmachari_avkash_vyay_niti.pdf, पृष्ठ 2]`**, but `CitationVerifier.sanitize_text()` only intercepts ASCII `p.`/`pp.`, leaving `verified_citations: []` and `stripped_citations: []`. |
| **`hi_04`** | `hi` | `True` | `True` | `False` | `0.6927` | `11_karmachari_avkash_vyay_niti.pdf` p. 2 | **Localized page-marker regex gap:** Answer contained all required facts (`15`, `25,000`) and cited **`[11_karmachari_avkash_vyay_niti.pdf, पृ. 2]`**, but `CitationVerifier` only matches `p.`/`pp.`, leaving `verified_citations: []`. |

### Concrete Remediation Backlog (For Next Patch)
1. **Indic Citation Normalization (`backend/app/generation/openui_stream.py`):** Extend `CitationVerifier` to recognize and canonicalize localized Hindi/Bengali page labels (`पृष्ठ`, `पृ.`, `পৃষ্ঠা`, `পৃ.`) to canonical `[doc_name, p. N]` while keeping strict top-5 verification and stripping unverified brackets.
2. **Per-Document RRF Diversity / Shortlist Headroom (`backend/app/retrieval/hybrid.py`):** Cap max chunks contributed by any single document in the pre-rerank RRF pool (e.g., max `3` chunks per `document_id` when total corpus docs `>= 5`) and widen `rerank_cap` slightly so 1,000+ page reference PDFs cannot monopolize all 10 shortlist slots over concise internal policies.
3. **Note on Earlier Bedrock `hi_05` Miss:** On `v257` Gemini, **`hi_05` passed all 3 gates** (`ans=True`, `recall=True`, `cite=True`, `top_score=0.566`, `9,371 ms`, `$0.00068`).

---

## 5. Latency & Cost Summary

### 5.1 Latest 45-Case Cold Evaluation (`v257`, `gemini-3.5-flash-lite`)

| Metric | P50 | P95 |
| :--- | :---: | :---: |
| **End-to-End Latency (`total_ms`, incl. Stage-1 short-circuits)** | `9,370.54 ms` | `15,329.62 ms` |
| **Retrieval (`retrieval_ms`, embed + PG17 HNSW + `'simple'`/`pg_trgm`)** | `957.48 ms` | `1,323.77 ms` |
| **Cross-Encoder Rerank (`rerank_ms`, ONNX CPU)** | `974.32 ms` | `1,116.81 ms` |
| **TTFT (`ttft_ms`)** | `5,851.66 ms` | `10,157.30 ms` |

- **Total Tokens (45 queries, 28 LLM calls + 17 `$0.00` Stage-1 abstentions):** `126,378` input / `14,399` output
- **Total Run Cost:** **`$0.018397`** (`$0.4088` per 1,000 mixed cold queries including `$0.00` Stage-1 rejections)

### 5.2 Retained Historical 10-User Concurrency Benchmark (`v107`, `us.amazon.nova-2-lite-v1:0`)

Full table preserved verbatim in [`docs/BENCHMARK_REPORT_v107_bedrock.md`](./BENCHMARK_REPORT_v107_bedrock.md):
- Shared 10-user Baseline P95: `11,175.1 ms` (`$0.1194 / 1k`)
- Optimized Cold 10-user P95: `8,774.4 ms` (**`-21.5%`** E2E, **`-37.4%`** pipeline-only, `$0.1103 / 1k`)
- Optimized Warm 10-user P95: `4,286.2 ms` (**`-61.6%`** E2E, **`$0.0238 / 1k`** = **`80.1%` cost savings**)

---

## 6. Deployment-Readiness, Tenant Isolation, Document-Access & Cache-Invalidation Tests

Added [`tests/functional/test_deployment_and_isolation.py`](../tests/functional/test_deployment_and_isolation.py) — **`8 passed in 33.91s`**:
1. `test_deployment_readiness_health_and_headers` — verifies `/health`, `/api/health`, `db=True`, `redis=True`, `embedding_dim=384`, `X-Request-ID`, and `X-RateLimit-*` headers.
2. `test_no_hardcoded_cloud_secrets_in_backend_source` — scans `backend/app/**/*.py` for hardcoded Gemini/AWS key patterns.
3. `test_document_access_validation_inline_stream_and_revocation` — verifies `400` on malformed UUIDs and unsupported extensions (`.exe`), `404` on missing UUIDs, `inline` + `private` streaming headers with exact content, and immediate `404` after deletion.
4. `test_cache_keys_isolate_document_scopes_and_models` — verifies Tier-1 and Tier-2 Redis keys differ strictly across `ALL`, `tenant-a`, `tenant-b`, `model_scope`, and `corpus_version`.
5. `test_document_scope_tenant_isolation_prevents_cross_doc_leakage` — uploads two conflicting tenant policies (`19-day` vs `73-day`), verifies strict `document_id` scoping on both cold retrieval and warm Tier-1 hits with zero cross-doc leakage.
6. `test_live_cache_invalidation_on_upload_and_delete` — verifies upload -> cold prime -> Tier-1 hit (`$0.00`, `tokens_in=0`) -> delete (`corpus_version++`) -> immediate abstention with zero stale marker leak.
7. `test_redis_version_namespace_isolation_unit` — confirms entries stored at `v9001` are unreachable at `v9002` or under another `document_id`.
8. `test_postgres_schema_documents_poc_rls_gap` — confirms `384d` schema and explicitly tracks whether `documents.tenant_id` / RLS exists (documenting the P0 multi-tenant production gap in `docs/LIMITATIONS_AND_PRODUCTION.md`).
