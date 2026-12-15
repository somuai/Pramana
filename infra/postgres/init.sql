-- Pramana PostgreSQL 17 + pgvector + pg_trgm Initialization Schema
-- Invariant: NEVER use 'english' FTS config; use 'simple' + pg_trgm for EN/HI/BN.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY,
    filename TEXT NOT NULL,
    file_hash TEXT UNIQUE NOT NULL,
    file_type TEXT NOT NULL,
    page_count INT NOT NULL,
    language TEXT DEFAULT 'en',
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chunks (
    id UUID PRIMARY KEY,
    document_id UUID REFERENCES documents(id) ON DELETE CASCADE,
    doc_name TEXT NOT NULL,
    page_number INT NOT NULL,
    section_title TEXT,
    chunk_index INT NOT NULL,
    content TEXT NOT NULL,
    contextual_content TEXT NOT NULL,
    embedding halfvec(384) NOT NULL,
    tsv tsvector GENERATED ALWAYS AS (
        to_tsvector('simple', coalesce(section_title, '') || ' ' || content)
    ) STORED,
    token_count INT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS corpus_state (
    id INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    corpus_version BIGINT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO corpus_state (id, corpus_version)
VALUES (1, 1)
ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS query_logs (
    id UUID PRIMARY KEY,
    request_id TEXT NOT NULL,
    pipeline_mode TEXT NOT NULL,
    query_text TEXT NOT NULL,
    detected_lang TEXT NOT NULL,
    abstained BOOLEAN NOT NULL,
    cache_tier TEXT,
    retrieval_ms FLOAT,
    rerank_ms FLOAT,
    ttft_ms FLOAT,
    ttfa_ms FLOAT,
    total_ms FLOAT,
    batch_size INT,
    queue_wait_ms FLOAT,
    tokens_in INT,
    tokens_out INT,
    estimated_usd FLOAT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
    ON chunks USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 64);

CREATE INDEX IF NOT EXISTS idx_chunks_tsv_gin
    ON chunks USING GIN (tsv);

CREATE INDEX IF NOT EXISTS idx_chunks_content_trgm
    ON chunks USING GIN (content gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_chunks_document_id
    ON chunks (document_id);

CREATE INDEX IF NOT EXISTS idx_query_logs_created_at
    ON query_logs (created_at DESC);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id UUID PRIMARY KEY,
    title TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id UUID PRIMARY KEY,
    session_id UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    openui_raw TEXT,
    citations_json JSONB,
    telemetry_json JSONB,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated_at
    ON chat_sessions (updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created
    ON chat_messages (session_id, created_at ASC);
