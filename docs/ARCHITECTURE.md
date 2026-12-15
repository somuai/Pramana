# Pramana System Architecture

Pramana is a production-grade Enterprise AI Knowledge Assistant combining multilingual hybrid retrieval on **PostgreSQL 17 (`pgvector` + `pg_trgm`)**, **ONNX CPU micro-batched inference**, **corpus-versioned two-tier Redis caching**, **two-stage hallucination control**, **single-pass OpenUI Lang streaming**, and **parallel clause-boundary multilingual voice (English, Hindi, Bengali)**.

---

## 1. High-Level System Topology

```mermaid
flowchart LR
    UI["React 19 + OpenUI 1.0 UI<br/>(Light Editorial 3-Pane Workspace)"] <-->|"WS /ws/chat & REST /api/*"| API["FastAPI Async Core<br/>(X-Request-ID + OpenTelemetry)"]

    API -->|"PRELOAD_STT=false lazy load<br/>Silero VAD + small int8"| STT["faster-whisper STT<br/>(or gemini-3.5-transcribe)"]
    API -->|"Tier 1 Exact (pre-embed)<br/>Tier 2 Semantic >=0.96"| Redis[("Redis 7<br/>v{corpus_version}:{lang}:*")]
    API -->|"AsyncDynamicBatcher<br/>embed<=16 | rerank<=64 | wait<=15ms"| ONNX["FastEmbed ONNX CPU<br/>multilingual-e5-small (384)<br/>jina-reranker-v2-multilingual"]
    API -->|"Concurrent Dense halfvec HNSW<br/>+ 'simple' FTS & pg_trgm"| PG[("PostgreSQL 17<br/>pgvector + pg_trgm")]
    API -->|"Stage 1 Gate -> Stage 2<br/>Single-Pass OpenUI + Citation Verifier"| GW["LLMGateway<br/>Bedrock Nova 2 Lite | Gemini 3.5 Flash-Lite | Mock"]
    GW -->|"Clause Stream (। . ? !)"| TTS["Parallel Background TTS<br/>edge-tts (EN/HI/BN) + Barge-in"]
    TTS -->|"Ordered audio_chunk"| UI
```

---

## 2. Streaming RAG, Citation Verification & Parallel Voice Sequence

```mermaid
sequenceDiagram
    autonumber
    participant U as User (React + OpenUI)
    participant WS as FastAPI /ws/chat
    participant R as Redis 7 (Versioned)
    participant B as AsyncDynamicBatcher + ONNX
    participant DB as PostgreSQL 17
    participant L as LLMGateway (Bedrock/Gemini/Mock)
    participant T as Parallel TTS Task (edge-tts)

    U->>WS: query / audio_query (+ lang, pipeline_mode)
    alt audio_query
        WS->>WS: STTService (faster-whisper + Silero VAD)
        WS-->>U: transcript {text, detected_lang}
    end
    WS->>DB: get_corpus_version() -> vN
    WS->>R: GET vN:{lang}:exact:{sha256(norm_q + sorted_doc_ids)}
    alt Tier 1 Exact Hit
        R-->>WS: cached OpenUI + citations ($0.00)
        WS-->>U: citations, ui_delta, audio_chunk(s), done
    else Tier 1 Miss
        WS->>B: embed_query_with_stats (batch<=16, wait<=15ms)
        B-->>WS: 384-dim unit vector
        WS->>R: check vN:{lang}:sem >= 0.96 cosine
        alt Tier 2 Semantic Hit
            R-->>WS: cached OpenUI + citations ($0.00)
            WS-->>U: citations, ui_delta, audio_chunk(s), done
        else Cache Miss -> Hybrid Retrieval
            par Concurrent PG17 Queries
                WS->>DB: Dense halfvec(384) HNSW top-25 (iterative_scan if filtered)
            and
                WS->>DB: Lexical 'simple' FTS + pg_trgm top-25
            end
            WS->>B: RRF (k=60) top-20 -> Rerank batcher (batch<=64)
            B-->>WS: Top-5 chunks + calibrated scores
            WS-->>U: citations (dense_rank, lexical_rank, rrf, rerank)
            alt max(rerank_scores) < ABSTENTION_THRESHOLD (0.45)
                WS-->>U: ui_delta AbstentionCallout ($0.00), audio_chunk, done
            else Grounded Generation
                par Single-Pass OpenUI + Parallel TTS
                    L-->>WS: LLMDelta stream
                    WS-->>U: ui_delta (verified [doc, p. X], stripped unverified)
                and
                    WS->>T: completed prose clauses (। . ? !)
                    T-->>U: ordered audio_chunk (en-IN / hi-IN / bn-IN)
                end
                WS->>R: SET Tier 1 + Tier 2 under vN:{lang}:
                WS->>DB: INSERT INTO query_logs
                WS-->>U: done (telemetry: retrieval_ms, rerank_ms, ttft_ms, ttfa_ms, usd)
            end
        end
    end
```

---

## 3. PostgreSQL 17 Entity-Relationship Diagram

```mermaid
erDiagram
    DOCUMENTS ||--o{ CHUNKS : "ON DELETE CASCADE"
    DOCUMENTS {
        uuid id PK
        text filename
        text file_hash UK "SHA-256 idempotency"
        text file_type "pdf | txt"
        int page_count
        text language "en | hi | bn"
        text status
        timestamptz created_at
    }
    CHUNKS {
        uuid id PK
        uuid document_id FK
        text doc_name
        int page_number "1-indexed"
        text section_title
        int chunk_index
        text content
        text contextual_content "Document | Page | Section header"
        halfvec384 embedding "HNSW m=16 ef_construction=64"
        tsvector tsv "GENERATED ALWAYS ('simple')"
        int token_count
        timestamptz created_at
    }
    CORPUS_STATE {
        int id PK "CHECK (id = 1)"
        bigint corpus_version "Atomic bump on insert/delete"
        timestamptz updated_at
    }
    QUERY_LOGS {
        uuid id PK
        text request_id "X-Request-ID + OTel"
        text pipeline_mode "optimized | baseline"
        text query_text
        text detected_lang
        boolean abstained
        text cache_tier
        float retrieval_ms
        float rerank_ms
        float ttft_ms
        float ttfa_ms
        float total_ms
        int batch_size
        float queue_wait_ms
        int tokens_in
        int tokens_out
        float estimated_usd
        timestamptz created_at
    }
```

---

## 4. Workspace Preview (1440px Obsidian UI)

![Pramana 3-Pane Mobbin Workspace](./screenshots/pramana_workspace_1440.png)
