# Limitations & Enterprise Production-Readiness Audit

This document separates what **Pramana** already implements and verifies cleanly in single-node/Docker Compose deployments from the mandatory controls required before regulated enterprise production rollout (SOC 2 Type II, GDPR, NIST AI RMF 1.0 / AI 600-1, OWASP LLM Top 10, HIPAA/ISO 27001).

---

## 1. Enterprise Compliance & Security Gap Matrix

| Domain / Control Standard | Current Status in Repository | Concrete Code Evidence | Required Production Remediation (Pre-Launch Blockers) |
| :--- | :--- | :--- | :--- |
| **AuthN / AuthZ & CORS (SOC 2 CC6.1, OWASP API)** | **Gap (P0 Blocker)** | `backend/app/main.py` sets `CORSMiddleware(allow_origins=["*"], allow_credentials=True)`. `/api/*` and `/ws/chat` lack corporate OIDC/JWT validation; `X-API-Key` is only hashed for rate-limit bucketing in `core/rate_limit.py`. | Terminate TLS 1.3 at ALB/API Gateway, enforce OIDC/SAML2 JWT verification (`sub`, `groups`, `tenant_id`) on every HTTP & WebSocket route, and restrict `allow_origins` to explicit app domains. |
| **Multi-Tenant Vector Isolation (RBAC / ABAC)** | **Gap (P0 Blocker)** | `documents` and `chunks` have no `tenant_id` or ACL columns; queries span the shared corpus unless `document_ids` is passed manually (`hybrid.py`). | Add `tenant_id` + `acl_roles` columns with **PostgreSQL Row-Level Security (RLS)** and inject JWT tenant/role predicates *inside* pre-filtered `halfvec` HNSW + `'simple'` FTS transactions (`SET LOCAL hnsw.iterative_scan = relaxed_order;`), and prefix Redis keys with `t:{tenant_id}:`. |
| **PII / PHI Redaction & ZDR (GDPR, HIPAA, NIST AI 600-1)** | **Gap (P0 Blocker)** | Raw queries, chunks, and transcripts are embedded (`embedder.py`), persisted in `query_logs` / `chat_messages`, and sent to AWS Bedrock / Gemini without DLP masking. | Insert Presidio / AWS Comprehend / Bedrock Guardrails PII/PHI redaction *before* embedding, logging, and LLM egress; sign Bedrock/Gemini ZDR enterprise agreements and configure automated retention TTLs on `query_logs` & `chat_sessions`. |
| **GDPR Art. 17 (Right to Erasure)** | **Partial** | `DELETE /api/documents/{id}` cascades chunks, removes files on disk, and increments `corpus_version` so prior Redis caches become unreachable immediately (`ingestion/service.py`). | Add explicit Redis `SCAN`/`UNLINK` purge jobs on erasure (rather than relying solely on version key invalidation + TTL) plus session/query-log scrubbers (`DELETE /api/tenants/{id}/user/{sub}`). |
| **OWASP LLM01 / LLM02 (Indirect Prompt Injection & Output Handling)** | **Partial** | Stage-1 pre-LLM abstention (`abstention.py`) and Stage-2 inline `[doc, p. X]` verification (`openui_stream.py`) prevent ungrounded citations; OpenUI React renderer avoids `dangerouslySetInnerHTML`. | Wrap untrusted retrieved PDF text in explicit non-instruction delimiters, scan ingested documents and retrieved chunks with AWS Bedrock Guardrails / Llama Guard classifiers against embedded injection payloads, and add strict Content-Security-Policy (CSP) headers. |
| **OWASP LLM04 / Availability (Rate Limits & Budget Guards)** | **Implemented (Single-Cluster)** | Atomic Redis Lua ZSET sliding-window limiter (`core/rate_limit.py`: `15/60s` uploads, `60/60s` chat/WS, `180/60s` reads) + token-budget caps (`llm_gateway.py`) + compact OpenUI prompt & `3,600`-char source context budget (`openui_prompt.py`). | Scope rate limits and monthly spend quotas per verified `tenant_id` (not client IP alone) and avoid fail-open bypasses on authenticated admin/upload paths during Redis partitions. |
| **Encryption at Rest, KMS & Secret Hygiene (SOC 2 CC6.7, NIST SC-12)** | **Partial** | Zero hardcoded credentials (`core/config.py`); Bedrock uses standard `boto3.Session()` IAM / VPC PrivateLink; startup fails fast when explicit provider credentials are missing. | Enable AWS KMS **Customer-Managed Keys (CMKs)** with automated rotation on RDS PostgreSQL 17, ElastiCache Redis 7, and encrypted S3/EFS document buckets (replacing local `./data/uploads`), plus TLS 1.3 between app pods, RDS, and Redis. |
| **Audit Logging, Traceability & SIEM (SOC 2 CC7.2, NIST AU-2/AU-9)** | **Partial** | `structlog` JSON logging + OpenTelemetry spans (`X-Request-ID`, `trace_id`, `span_id`), `query_logs` latency/cost table, and `corpus_version` tracking are active (`core/logging.py`). | Export OTLP logs/spans (`OTEL_EXPORTER_OTLP_ENDPOINT`) into immutable WORM SIEM storage (CloudTrail / Datadog / Splunk) with actor identity (`sub`), retrieved chunk IDs, guardrail blocks, and anomaly alerting. |
| **CI/CD Gating & Deterministic Supply Chain** | **Implemented** | 45 automated `pytest` tests (`tests/`), CLI-synced OpenUI schema manifest (`/api/openui/schema`), 45-case multilingual `evals/run_evals.py`, and reproducible 10-user `benchmarks/run_benchmarks.py`. | Gate production deploys on Ragas/TruLens RAG Triad drift alerts alongside model version pinning (SHA digests for container base images and ONNX models). |

---

## 2. Known Local / CPU Constraints & Commercial Licensing

1. **Multilingual Reranker Licensing (`CC-BY-NC-4.0`) — Commercial Blocker:**
   - Default `jinaai/jina-reranker-v2-base-multilingual` is licensed for **non-commercial** use (`CC-BY-NC-4.0`).
   - **Remediation:** Set `RERANK_MODEL=BAAI/bge-reranker-v2-m3` (`onnx-community/bge-reranker-v2-m3-ONNX`, **Apache-2.0**) before commercial rollout.
2. **Cross-Encoder CPU Throughput Under Heavy Concurrency:**
   - FP32 ONNX (~278M params) saturates CPU cores under high concurrent cold-cache loads (~3.5 s rerank on 20 pairs across 492p PDFs).
   - **Remediation:** Deploy INT8 quantized ONNX or GPU inference (`onnxruntime-gpu` / Triton) across horizontally scaled stateless ECS/EKS pods.
3. **PDF Footer Line Wrapping:**
   - Repeated margin stripping removes exact top/bottom lines appearing across `>= 50%` of pages; multi-line wrapped footers may retain non-final wrapped lines.
4. **Online `edge-tts` Dependency:**
   - `edge-tts` calls Microsoft Edge's online neural TTS service (`en-IN-NeerjaNeural`, `hi-IN-SwaraNeural`, `bn-IN-TanishaaNeural`), degrading gracefully to WAV when offline. For air-gapped VPCs, use `TTS_PROVIDER=gemini` over Private Service Connect or self-host Piper/Kokoro ONNX TTS.
5. **Single-Node Persistence & HA:**
   - `docker-compose.yml` runs single-container Postgres, Redis, Backend, and Nginx. Production requires Multi-AZ RDS PostgreSQL 17 with PITR backups, Multi-AZ ElastiCache Redis 7 with TLS + AUTH, and S3 object storage for uploaded PDFs.
