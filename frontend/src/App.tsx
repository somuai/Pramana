import * as React from "react";
import { createTheme, ThemeProvider } from "@openuidev/react-ui";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { CenterEditorialCanvas } from "@/components/CenterEditorialCanvas";
import { DocumentViewerDrawer } from "@/components/DocumentViewerDrawer";
import { LeftKnowledgeRail } from "@/components/LeftKnowledgeRail";
import {
  type InspectorTab,
  RightEvidenceInspector,
} from "@/components/RightEvidenceInspector";
import { useChatWebSocket } from "@/hooks/useChatWebSocket";
import { useVoiceAudioQueue } from "@/hooks/useVoiceAudioQueue";
import {
  deleteDocument,
  deleteSession,
  fetchDocuments,
  fetchHealth,
  fetchSessionDetail,
  fetchSessions,
  synthesizeTtsSpeech,
  uploadDocuments,
} from "@/lib/api";
import { EASE_OUT } from "@/lib/core-motion";
import { normalizeDocName } from "@/lib/utils";
import type {
  ChatSessionSummary,
  ConversationTurn,
  DocumentItem,
  HealthResponse,
  ModelPreference,
  PipelineMode,
  SupportedLang,
} from "@/types/pramana";

function createSessionUuid(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

const pramanaLightTheme = createTheme({
  background: "#FFFFFF",
  foreground: "#FFFFFF",
  sunk: "#F7F6F3",
  elevated: "#FAF9F7",
  borderDefault: "#E6E4DF",
  borderInteractive: "#D6D3CC",
  textNeutralPrimary: "#18181B",
  textNeutralSecondary: "#52525B",
  textNeutralTertiary: "#78716C",
  interactiveAccentDefault: "#1D4ED8",
  interactiveAccentHover: "#1E40AF",
  textBrand: "#1D4ED8",
  fontBody: '"Plus Jakarta Sans", "Inter", sans-serif',
  fontHeading: '"Plus Jakarta Sans", "Inter", sans-serif',
  fontLabel: '"Plus Jakarta Sans", "Inter", sans-serif',
  fontNumbers: '"Inter", "Plus Jakarta Sans", sans-serif',
  fontCode: '"JetBrains Mono", monospace',
  defaultChartPalette: [
    "#1D4ED8",
    "#0F766E",
    "#B45309",
    "#4338CA",
    "#57534E",
    "#0369A1",
  ],
});

export function App() {
  const [health, setHealth] = React.useState<HealthResponse | null>(null);
  const [documents, setDocuments] = React.useState<DocumentItem[]>([]);
  const [sessions, setSessions] = React.useState<ChatSessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = React.useState<string>(() =>
    createSessionUuid(),
  );
  const [corpusVersion, setCorpusVersion] = React.useState<number>(1);
  const [selectedDocIds, setSelectedDocIds] = React.useState<string[]>([]);

  const [isLoadingDocs, setIsLoadingDocs] = React.useState<boolean>(true);
  const [isUploading, setIsUploading] = React.useState<boolean>(false);
  const [uploadMessage, setUploadMessage] = React.useState<string | null>(null);
  const [uploadError, setUploadError] = React.useState<string | null>(null);
  const [deletingDocId, setDeletingDocId] = React.useState<string | null>(null);

  const [lang, setLang] = React.useState<SupportedLang>("auto");
  const [pipelineMode, setPipelineMode] =
    React.useState<PipelineMode>("optimized");
  const [modelPreference, setModelPreference] =
    React.useState<ModelPreference>("auto");
  const [voiceEnabled, setVoiceEnabled] = React.useState<boolean>(true);

  const [selectedTurnId, setSelectedTurnId] = React.useState<string | null>(
    null,
  );
  const [inspectorTab, setInspectorTab] =
    React.useState<InspectorTab>("evidence");
  const [inspectorOpen, setInspectorOpen] = React.useState<boolean>(false);
  const [activeChunkId, setActiveChunkId] = React.useState<string | null>(null);

  const [viewerDoc, setViewerDoc] = React.useState<DocumentItem | null>(null);
  const [viewerMissingRef, setViewerMissingRef] = React.useState<{
    docName: string;
    pageNumber: number;
  } | null>(null);
  const [viewerPage, setViewerPage] = React.useState<number>(1);
  const [viewerSearch, setViewerSearch] = React.useState<string>("");

  const voice = useVoiceAudioQueue();

  const refreshWorkspace = React.useCallback(async () => {
    setIsLoadingDocs(true);
    try {
      const [healthRes, docsRes, sessRes] = await Promise.all([
        fetchHealth(),
        fetchDocuments(),
        fetchSessions().catch(() => ({ sessions: [], total: 0 })),
      ]);
      setHealth(healthRes);
      setDocuments(docsRes.documents);
      setCorpusVersion(docsRes.corpus_version);
      setSessions(sessRes.sessions);
    } catch {
      // Keep current state if transient reload error occurs
    } finally {
      setIsLoadingDocs(false);
    }
  }, []);

  React.useEffect(() => {
    void refreshWorkspace();
  }, [refreshWorkspace]);

  const ws = useChatWebSocket({
    onAudioChunk: (chunk) => {
      voice.enqueueChunk(chunk);
    },
    onTurnDone: () => {
      void fetchHealth()
        .then((h) => {
          setHealth(h);
          setCorpusVersion(h.corpus_version);
          if (h.document_count > 0) {
            void fetchDocuments()
              .then((docsRes) => {
                setDocuments(docsRes.documents);
                setCorpusVersion(docsRes.corpus_version);
              })
              .catch(() => {});
          }
        })
        .catch(() => {});
      void fetchSessions()
        .then((s) => setSessions(s.sessions))
        .catch(() => {});
    },
  });

  React.useEffect(() => {
    if (ws.connectionStatus === "open" && (documents.length === 0 || !health)) {
      void refreshWorkspace();
    }
  }, [ws.connectionStatus, documents.length, health, refreshWorkspace]);

  const inspectedTurn =
    ws.turns.find((t) => t.id === selectedTurnId) ?? ws.latestTurn;

  // Auto-select latest turn and reveal Inspector when citations arrive
  React.useEffect(() => {
    if (ws.latestTurn) {
      setSelectedTurnId(ws.latestTurn.id);
    }
  }, [ws.latestTurn?.id]);

  React.useEffect(() => {
    if ((inspectedTurn?.citations.length ?? 0) > 0) {
      setInspectorOpen(true);
    }
  }, [inspectedTurn?.citations.length]);

  const handleUploadFiles = async (files: File[]) => {
    setIsUploading(true);
    setUploadMessage(null);
    setUploadError(null);
    try {
      const res = await uploadDocuments(files);
      setCorpusVersion(res.corpus_version);
      const dedupCount = res.documents.filter((d) => d.deduplicated).length;
      const newCount = res.documents.length - dedupCount;
      setUploadMessage(
        newCount > 0
          ? `Indexed ${newCount} file(s)${dedupCount > 0 ? ` · ${dedupCount} deduped` : ""} (v${res.corpus_version})`
          : `${dedupCount} file(s) already indexed`,
      );
      await refreshWorkspace();
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to upload document.",
      );
    } finally {
      setIsUploading(false);
    }
  };

  const handleDeleteDocument = async (documentId: string) => {
    setDeletingDocId(documentId);
    setUploadMessage(null);
    setUploadError(null);
    try {
      const res = await deleteDocument(documentId);
      setCorpusVersion(res.corpus_version);
      setDocuments((prev) => prev.filter((d) => d.id !== documentId));
      setSelectedDocIds((prev) => prev.filter((id) => id !== documentId));
      if (viewerDoc?.id === documentId) {
        setViewerDoc(null);
      }
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to delete document.",
      );
    } finally {
      setDeletingDocId(null);
    }
  };

  const handleToggleDocFilter = (documentId: string) => {
    setSelectedDocIds((prev) =>
      prev.includes(documentId)
        ? prev.filter((id) => id !== documentId)
        : [...prev, documentId],
    );
  };

  const handleOpenDocument = (doc: DocumentItem, page = 1, search = "") => {
    setViewerMissingRef(null);
    setViewerDoc(doc);
    setViewerPage(Math.max(1, page));
    setViewerSearch(search);
  };

  const handleOpenDocumentByRef = (
    docId: string,
    docName: string,
    pageNumber: number,
  ) => {
    const found =
      documents.find((d) => d.id === docId) ??
      documents.find(
        (d) => normalizeDocName(d.filename) === normalizeDocName(docName),
      );
    if (found) {
      handleOpenDocument(found, pageNumber, inspectedTurn?.query ?? "");
    } else {
      setViewerDoc(null);
      setViewerPage(Math.max(1, pageNumber));
      setViewerMissingRef({ docName, pageNumber });
    }
  };

  const handleNewChat = () => {
    voice.stop();
    ws.sendBargeIn(true);
    ws.clearTurns();
    setSelectedTurnId(null);
    setActiveChunkId(null);
    setInspectorOpen(false);
    setActiveSessionId(createSessionUuid());
  };

  const handleSelectSession = async (sessionId: string) => {
    if (sessionId === activeSessionId && ws.turns.length > 0) return;
    voice.stop();
    ws.sendBargeIn(true);
    try {
      const detail = await fetchSessionDetail(sessionId);
      setActiveSessionId(sessionId);
      ws.loadSessionTurns(detail);
      setSelectedTurnId(null);
      setActiveChunkId(null);
      const hasCitations = detail.messages.some(
        (m) => Array.isArray(m.citations) && m.citations.length > 0,
      );
      setInspectorOpen(hasCitations);
    } catch {
      // Ignore if session was deleted externally
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    try {
      await deleteSession(sessionId);
      setSessions((prev) => prev.filter((s) => s.id !== sessionId));
      if (sessionId === activeSessionId) {
        handleNewChat();
      }
    } catch {
      // Ignore transient failure
    }
  };

  const handleSendQuery = (query: string) => {
    voice.resetQueue();
    setActiveChunkId(null);
    const id = ws.sendQuery({
      query,
      lang,
      pipeline_mode: pipelineMode,
      model_preference: modelPreference,
      voice_enabled: voiceEnabled,
      document_ids: selectedDocIds.length > 0 ? selectedDocIds : undefined,
      session_id: activeSessionId,
    });
    if (id) setSelectedTurnId(id);
  };

  const handleBargeIn = () => {
    voice.stop();
    ws.sendBargeIn();
  };

  const handleStartRecording = () => {
    if (ws.isStreaming || voice.isPlaying) {
      ws.sendBargeIn();
    }
    void voice.startRecording();
  };

  const handleStopAndSendRecording = async () => {
    const payload = await voice.stopRecording();
    if (!payload) return;
    voice.resetQueue();
    setActiveChunkId(null);
    const id = ws.sendAudioQuery({
      audio_b64: payload.audio_b64,
      mime_type: payload.mime_type,
      lang,
      pipeline_mode: pipelineMode,
      model_preference: modelPreference,
      voice_enabled: voiceEnabled,
      document_ids: selectedDocIds.length > 0 ? selectedDocIds : undefined,
      session_id: activeSessionId,
    });
    if (id) setSelectedTurnId(id);
  };

  const handleCitationClick = (
    turnId: string,
    docName: string,
    pageNumber: number,
  ) => {
    setSelectedTurnId(turnId);
    setInspectorTab("evidence");
    setInspectorOpen(true);
    const targetTurn = ws.turns.find((t) => t.id === turnId);
    if (!targetTurn) return;

    const normTarget = normalizeDocName(docName);
    const stemTarget = normTarget.replace(/\.[^.]+$/, "");
    const match =
      targetTurn.citations.find(
        (c) =>
          (normalizeDocName(c.doc_name) === normTarget ||
            normalizeDocName(c.doc_name).replace(/\.[^.]+$/, "") ===
              stemTarget) &&
          Number(c.page_number) === pageNumber,
      ) ??
      targetTurn.citations.find(
        (c) =>
          normalizeDocName(c.doc_name) === normTarget ||
          normalizeDocName(c.doc_name).replace(/\.[^.]+$/, "") === stemTarget,
      );

    if (match) {
      setActiveChunkId(match.chunk_id);
    }
  };

  const scopedDocuments = React.useMemo(
    () => documents.filter((d) => selectedDocIds.includes(d.id)),
    [documents, selectedDocIds],
  );

  const handleOpenSourcesForTurn = (turnId: string) => {
    setSelectedTurnId(turnId);
    setInspectorTab("evidence");
    setInspectorOpen(true);
  };

  const handleSpeakTurn = async (turn: ConversationTurn) => {
    const text = turn.openuiText.trim();
    if (!text) return;
    voice.stop();
    voice.resetQueue();
    try {
      const tts = await synthesizeTtsSpeech(
        text,
        turn.telemetry?.detected_lang ?? (lang === "auto" ? undefined : lang),
      );
      if (tts.audio_b64) {
        voice.enqueueChunk({
          seq: 0,
          mime_type: tts.mime_type,
          data_b64: tts.audio_b64,
          clause_text: tts.clean_text || "Speaking response...",
        });
      }
    } catch {
      // Ignore transient TTS failure cleanly
    }
  };

  return (
    <ThemeProvider mode="light" lightTheme={pramanaLightTheme}>
      <MotionConfig reducedMotion="user">
        <div className="flex h-full w-full max-w-full overflow-hidden bg-white text-[#18181B]">
          <LeftKnowledgeRail
            documents={documents}
            sessions={sessions}
            activeSessionId={activeSessionId}
            corpusVersion={corpusVersion}
            health={health}
            selectedDocIds={selectedDocIds}
            isLoadingDocs={isLoadingDocs}
            isUploading={isUploading}
            uploadMessage={uploadMessage}
            uploadError={uploadError}
            deletingDocId={deletingDocId}
            onUploadFiles={handleUploadFiles}
            onDeleteDocument={handleDeleteDocument}
            onOpenDocument={(doc) => handleOpenDocument(doc, 1)}
            onToggleDocFilter={handleToggleDocFilter}
            onClearDocFilter={() => setSelectedDocIds([])}
            onNewChat={handleNewChat}
            onSelectSession={(sid) => void handleSelectSession(sid)}
            onDeleteSession={(sid) => void handleDeleteSession(sid)}
            onRefresh={() => void refreshWorkspace()}
          />

          <CenterEditorialCanvas
            turns={ws.turns}
            selectedTurnId={selectedTurnId}
            activeChunkId={activeChunkId}
            connectionStatus={ws.connectionStatus}
            activeProvider={health?.active_llm_provider}
            availableProviders={health?.available_llm_providers}
            isStreaming={ws.isStreaming}
            isPlayingAudio={voice.isPlaying}
            isRecording={voice.isRecording}
            waveformBars={voice.waveformBars}
            activeClauseText={voice.activeClauseText}
            micError={voice.micError}
            lang={lang}
            pipelineMode={pipelineMode}
            modelPreference={modelPreference}
            voiceEnabled={voiceEnabled}
            scopedDocuments={scopedDocuments}
            totalDocCount={documents.length}
            inspectorOpen={inspectorOpen}
            onToggleInspector={() => setInspectorOpen((prev) => !prev)}
            onOpenSourcesForTurn={handleOpenSourcesForTurn}
            onToggleDocFilter={handleToggleDocFilter}
            onClearDocFilter={() => setSelectedDocIds([])}
            onChangeLang={setLang}
            onChangePipelineMode={setPipelineMode}
            onChangeModelPreference={setModelPreference}
            onToggleVoiceEnabled={() => setVoiceEnabled((v) => !v)}
            onSendQuery={handleSendQuery}
            onSpeakTurn={(turn) => void handleSpeakTurn(turn)}
            onStartRecording={handleStartRecording}
            onStopAndSendRecording={() => void handleStopAndSendRecording()}
            onBargeIn={handleBargeIn}
            onSelectTurn={(id) => {
              if (id !== selectedTurnId) {
                setSelectedTurnId(id);
                setActiveChunkId(null);
              }
            }}
            onCitationClick={handleCitationClick}
            onClearTurns={handleNewChat}
          />

          <AnimatePresence initial={false}>
            {inspectorOpen && (
              <motion.div
                key="right-inspector-drawer"
                initial={{ opacity: 0, x: 18 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: 18 }}
                transition={{ duration: 0.18, ease: EASE_OUT }}
                className="h-full shrink-0"
              >
                <RightEvidenceInspector
                  citations={inspectedTurn?.citations ?? []}
                  telemetry={inspectedTurn?.telemetry ?? null}
                  activeTab={inspectorTab}
                  activeChunkId={activeChunkId}
                  onTabChange={setInspectorTab}
                  onSelectChunk={(chunkId) => setActiveChunkId(chunkId)}
                  onOpenDocumentPage={handleOpenDocumentByRef}
                  onClose={() => setInspectorOpen(false)}
                />
              </motion.div>
            )}
          </AnimatePresence>

          <DocumentViewerDrawer
            document={viewerDoc}
            missingDocRef={viewerMissingRef}
            pageNumber={viewerPage}
            searchQuery={viewerSearch}
            onPageChange={setViewerPage}
            onClose={() => {
              setViewerDoc(null);
              setViewerMissingRef(null);
            }}
          />
        </div>
      </MotionConfig>
    </ThemeProvider>
  );
}

export default App;
