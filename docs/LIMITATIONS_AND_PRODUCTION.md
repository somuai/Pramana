# Limitations & Production Readiness Guide

## 1. Known Local / CPU Constraints
1. **Cross-Encoder CPU Throughput Under Heavy Concurrency:**
   - `jinaai/jina-reranker-v2-base-multilingual` executes FP32 ONNX (~278M parameters) on CPU at ~10–14 `(query, chunk)` pairs/second across cores. Single-request cold latency is ~1.5 s, whereas 10 simultaneous cold-cache queries (200 cross-encoder pairs) saturate CPU threads.
   - **Production Mitigation:** Deploy the quantized INT8 ONNX variant (`onnx/model_int8.onnx`), swap to GPU inference (`onnxruntime-gpu` / Triton Inference Server), or run `BAAI/bge-reranker-v2-m3` INT8 (`~0.57 GB`) across horizontally scaled stateless backend pods behind an ALB.
2. **Multilingual Reranker Licensing (`CC-BY-NC-4.0`):**
   - `jinaai/jina-reranker-v2-base-multilingual` is licensed for **non-commercial** evaluation (`CC-BY-NC-4.0`).
   - **Production Mitigation:** Set `RERANK_MODEL=BAAI/bge-reranker-v2-m3` (supported in FastEmbed via `onnx-community/bge-reranker-v2-m3-ONNX`, **Apache-2.0**) before commercial rollout.
3. **PDF Footer Line Wrapping:**
   - Repeated margin stripping removes exact top/bottom lines appearing across `>= 50%` of pages; if a PDF footer wraps across two physical text lines on a single page, only the final line is stripped automatically.
4. **Online `edge-tts` Dependency:**
   - `edge-tts` calls Microsoft Edge's online neural TTS endpoint (`en-IN-NeerjaNeural`, `hi-IN-SwaraNeural`, `bn-IN-TanishaaNeural`). When offline or rate-limited, `TTSService` degrades gracefully to valid minimal WAV frames; for air-gapped VPCs, route `TTS_PROVIDER=gemini` (`gemini-3.8-flash-lite-tts` over Private Service Connect) or self-host Piper/Kokoro ONNX TTS.

---

## 2. Production Hardening Checklist
- **AWS VPC PrivateLink & IAM:** Run `LLM_PROVIDER=bedrock` inside ECS Fargate / EKS with IAM task roles (zero static AWS keys) communicating over VPC Interface Endpoints (`com.amazonaws.<region>.bedrock-runtime`) and AWS KMS CMKs for RDS PostgreSQL 17 and ElastiCache Redis 7.
- **Tenant Isolation & Row-Level Security:** Partition or scope `documents` and `chunks` with `tenant_id` enforced via PostgreSQL Row-Level Security (RLS) alongside `SET LOCAL hnsw.iterative_scan = relaxed_order;` inside tenant transactions, and include `tenant_id` in Redis cache prefixes (`t:{tenant_id}:v{corpus_version}:{lang}:`).
- **Observability Export:** Configure `OTEL_EXPORTER_OTLP_ENDPOINT` to ship FastAPI + `rag.pipeline` OpenTelemetry spans and `structlog` JSON records (`X-Request-ID`, `trace_id`, `span_id`) to Grafana Tempo / CloudWatch / Datadog.
- **Rate Limiting & Auth:** Front `/api/*` and `/ws/chat` with OIDC JWT verification (matching `01_infosec_access_control_policy.pdf`) and Redis sliding-window rate limits per tenant tier (`120 / 600 / 3,000 req/min`).
