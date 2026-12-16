export type SupportedLang = "auto" | "en" | "hi" | "bn";
export type ResolvedLang = "en" | "hi" | "bn";
export type PipelineMode = "optimized" | "baseline";
export type ActiveProvider = "bedrock" | "gemini" | "mock";
export type ModelPreference = "auto" | "bedrock" | "gemini";

export interface HealthResponse {
  status: "healthy" | "degraded";
  db: boolean;
  redis: boolean;
  active_llm_provider: ActiveProvider;
  active_llm_model: string;
  available_llm_providers?: ActiveProvider[];
  embedding_model: string;
  embedding_dim: number;
  rerank_model: string;
  corpus_version: number;
  document_count: number;
}

export interface DocumentItem {
  id: string;
  filename: string;
  file_hash: string;
  file_type: string;
  page_count: number;
  language: string;
  status: string;
  chunk_count: number;
  created_at?: string | null;
}

export interface DocumentsListResponse {
  documents: DocumentItem[];
  total: number;
  corpus_version: number;
}

export interface UploadDocumentsResponse {
  documents: Array<DocumentItem & { deduplicated: boolean }>;
  corpus_version: number;
}

export interface DeleteDocumentResponse {
  deleted: boolean;
  id: string;
  corpus_version: number;
}

export interface CitationChunk {
  chunk_id: string;
  document_id: string;
  doc_name: string;
  page_number: number;
  section_title: string;
  chunk_index: number;
  content: string;
  dense_rank: number | null;
  lexical_rank: number | null;
  rrf_score: number;
  rerank_score: number;
}

export interface VerifiedCitationRef {
  doc_name: string;
  page_number: number;
}

export interface PipelineTelemetry {
  request_id: string;
  pipeline_mode: PipelineMode;
  detected_lang: ResolvedLang | string;
  corpus_version: number;
  abstained: boolean;
  cache_tier: "tier1_exact" | "tier2_semantic" | null;
  retrieval_ms: number;
  rerank_ms: number;
  ttft_ms: number;
  ttfa_ms: number | null;
  total_ms: number;
  batch_size: number;
  queue_wait_ms: number;
  tokens_in: number;
  tokens_out: number;
  estimated_usd: number;
  provider: ActiveProvider | string;
  model_id: string;
  routing_reason?: string | null;
  session_id?: string | null;
  raw_query?: string | null;
  rewritten_query?: string | null;
}

export interface ChatSessionSummary {
  id: string;
  title: string;
  message_count: number;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ChatSessionMessage {
  id: string;
  session_id: string;
  role: "user" | "assistant";
  content: string;
  openui_raw?: string | null;
  citations?: CitationChunk[];
  telemetry?: PipelineTelemetry | null;
  created_at?: string | null;
}

export interface ChatSessionDetail {
  id: string;
  title: string;
  created_at?: string | null;
  updated_at?: string | null;
  messages: ChatSessionMessage[];
}

export interface WsStageEvent {
  type: "stage";
  stage: string;
  message: string;
}

export interface WsCitationsEvent {
  type: "citations";
  citations: CitationChunk[];
}

export interface WsUiDeltaEvent {
  type: "ui_delta";
  delta: string;
}

export interface WsAudioChunkEvent {
  type: "audio_chunk";
  seq: number;
  mime_type: string;
  data_b64: string;
  clause_text?: string;
}

export interface WsTranscriptEvent {
  type: "transcript";
  text: string;
  detected_lang: string;
  duration_ms?: number;
}

export interface WsDoneEvent {
  type: "done";
  abstained?: boolean;
  verified_citations?: VerifiedCitationRef[];
  stripped_citations?: string[];
  spoken_clauses?: string[];
  telemetry: PipelineTelemetry;
}

export interface WsErrorEvent {
  type: "error";
  detail?: string;
  message?: string;
}

export interface WsPongEvent {
  type: "pong";
  ts?: number;
}

export type WsIncomingFrame =
  | WsStageEvent
  | WsCitationsEvent
  | WsUiDeltaEvent
  | WsAudioChunkEvent
  | WsTranscriptEvent
  | WsDoneEvent
  | WsErrorEvent
  | WsPongEvent;

export type ExecutionStepKey = "cache" | "retrieval" | "rerank" | "generation" | "voice" | "done";

export interface ExecutionStageState {
  currentStage: string | null;
  statusMessage: string;
  completedStages: string[];
  abstained: boolean;
  cacheHit: "tier1_exact" | "tier2_semantic" | null;
}

export interface ConversationTurn {
  id: string;
  query: string;
  lang: SupportedLang;
  pipelineMode: PipelineMode;
  voiceEnabled: boolean;
  openuiText: string;
  isStreaming: boolean;
  citations: CitationChunk[];
  verifiedCitations: VerifiedCitationRef[];
  strippedCitations: string[];
  telemetry: PipelineTelemetry | null;
  stageState: ExecutionStageState;
  error: string | null;
  createdAt: number;
}
