import * as React from "react";
import { useAutoAnimate } from "@formkit/auto-animate/react";
import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import { motion } from "motion/react";
import {
  CheckSquare,
  FileText,
  History,
  Loader2,
  MessageSquare,
  Plus,
  RefreshCw,
  Search,
  Square,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { PramanaLogo } from "@/components/PramanaLogo";
import {
  Collapsible,
  CollapsibleIndicator,
  CollapsiblePanel,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { SPRING_LAYOUT } from "@/lib/core-motion";
import { formatDocTitle } from "@/lib/formatDocTitle";
import { cn } from "@/lib/utils";
import type {
  ChatSessionSummary,
  DocumentItem,
  HealthResponse,
} from "@/types/pramana";

gsap.registerPlugin(useGSAP);

export interface LeftKnowledgeRailProps {
  documents: DocumentItem[];
  sessions: ChatSessionSummary[];
  activeSessionId: string;
  corpusVersion: number;
  health: HealthResponse | null;
  selectedDocIds: string[];
  isLoadingDocs: boolean;
  isUploading: boolean;
  uploadMessage: string | null;
  uploadError: string | null;
  deletingDocId: string | null;
  onUploadFiles: (files: File[]) => void;
  onDeleteDocument: (documentId: string) => void;
  onOpenDocument: (doc: DocumentItem) => void;
  onToggleDocFilter: (documentId: string) => void;
  onClearDocFilter: () => void;
  onNewChat: () => void;
  onSelectSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void;
  onRefresh: () => void;
}

const LANG_LABEL_MAP: Record<string, string> = {
  en: "EN",
  hi: "HI",
  bn: "BN",
};

const INGESTION_STAGES = ["Parse", "Chunk", "Embed", "Indexed"] as const;

export function LeftKnowledgeRail({
  documents,
  sessions,
  activeSessionId,
  corpusVersion,
  health,
  selectedDocIds,
  isLoadingDocs,
  isUploading,
  uploadMessage,
  uploadError,
  deletingDocId,
  onUploadFiles,
  onDeleteDocument,
  onOpenDocument,
  onToggleDocFilter,
  onClearDocFilter,
  onNewChat,
  onSelectSession,
  onDeleteSession,
  onRefresh,
}: LeftKnowledgeRailProps) {
  const [isDragging, setIsDragging] = React.useState(false);
  const [activeIngestStep, setActiveIngestStep] = React.useState<number>(-1);
  const [railFilter, setRailFilter] = React.useState("");
  const [historyOpen, setHistoryOpen] = React.useState(true);
  const [docsOpen, setDocsOpen] = React.useState(true);
  const fileInputRef = React.useRef<HTMLInputElement | null>(null);
  const stepperRef = React.useRef<HTMLDivElement | null>(null);
  const [docListRef] = useAutoAnimate<HTMLDivElement>({ duration: 160 });

  const normalizedFilter = railFilter.trim().toLowerCase();
  const filteredSessions = React.useMemo(() => {
    if (!normalizedFilter) return sessions.slice(0, 12);
    return sessions
      .filter((s) => s.title.toLowerCase().includes(normalizedFilter))
      .slice(0, 12);
  }, [sessions, normalizedFilter]);

  const filteredDocuments = React.useMemo(() => {
    if (!normalizedFilter) return documents;
    return documents.filter(
      (d) =>
        d.filename.toLowerCase().includes(normalizedFilter) ||
        formatDocTitle(d.filename).toLowerCase().includes(normalizedFilter) ||
        d.language.toLowerCase().includes(normalizedFilter),
    );
  }, [documents, normalizedFilter]);

  React.useEffect(() => {
    if (!isUploading) {
      if (uploadMessage) {
        setActiveIngestStep(3);
        const timer = window.setTimeout(() => setActiveIngestStep(-1), 2400);
        return () => window.clearTimeout(timer);
      }
      setActiveIngestStep(-1);
      return;
    }
    setActiveIngestStep(0);
    const t1 = window.setTimeout(() => setActiveIngestStep(1), 500);
    const t2 = window.setTimeout(() => setActiveIngestStep(2), 1100);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
    };
  }, [isUploading, uploadMessage]);

  useGSAP(
    () => {
      if (activeIngestStep < 0 || !stepperRef.current) return;
      const bar = stepperRef.current.querySelector("[data-ingest-fill]");
      if (!bar) return;
      const targetScale = (activeIngestStep + 1) / INGESTION_STAGES.length;
      gsap.to(bar, {
        scaleX: targetScale,
        duration: 0.35,
        ease: "power2.out",
      });
      if (isUploading) {
        gsap.fromTo(
          bar,
          { opacity: 0.72 },
          {
            opacity: 1,
            duration: 0.65,
            repeat: -1,
            yoyo: true,
            ease: "sine.inOut",
          },
        );
      } else {
        gsap.killTweensOf(bar, "opacity");
        gsap.set(bar, { opacity: 1 });
      }
    },
    { scope: stepperRef, dependencies: [activeIngestStep, isUploading] },
  );

  const handleDrop = (e: React.DragEvent<HTMLElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    const files = Array.from(e.dataTransfer.files).filter((f) =>
      /\.(pdf|txt)$/i.test(f.name),
    );
    if (files.length > 0) {
      onUploadFiles(files);
    }
  };

  const handleFileInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files ? Array.from(e.target.files) : [];
    if (files.length > 0) {
      onUploadFiles(files);
    }
    e.target.value = "";
  };

  return (
    <aside
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragging(true);
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={handleDrop}
      className={cn(
        "flex h-full w-[256px] shrink-0 flex-col border-r border-[#E6E4DF] bg-[#F7F6F3] transition-colors",
        isDragging && "bg-[#EFF6FF]/60",
      )}
    >
      {/* Calm Header: Wordmark + New Chat + Compact Upload Action */}
      <div className="px-3.5 pt-3.5 pb-2.5 space-y-2.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <PramanaLogo size={20} className="shrink-0" />
            <h1 className="font-editorial text-[21px] font-medium tracking-[-0.02em] text-[#18181B] leading-none">
              Pramana
            </h1>
            <span
              className="font-mono text-[10.5px] tabular-nums text-[#78716C] pt-0.5"
              title="Active cache corpus version"
            >
              v{corpusVersion}
            </span>
            {health?.status === "healthy" && (
              <span
                className="h-1.5 w-1.5 rounded-full bg-[#166534]"
                title="Services healthy"
              />
            )}
          </div>

          <button
            type="button"
            onClick={onRefresh}
            title="Refresh sources and history"
            aria-label="Refresh sources and history"
            className="flex h-6 w-6 items-center justify-center rounded-md text-[#78716C] hover:bg-[#ECEAE4] hover:text-[#18181B] transition-colors cursor-pointer"
          >
            <RefreshCw
              className={cn("h-3 w-3", isLoadingDocs && "animate-spin")}
            />
          </button>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onNewChat}
            className="font-ui inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-[#E6E4DF] bg-white px-2.5 py-1.5 text-[12px] font-medium text-[#18181B] hover:border-[#D6D3CC] hover:bg-[#FAF9F7] transition-colors cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5 text-[#1D4ED8]" />
            <span>New chat</span>
          </button>

          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.txt,application/pdf,text/plain"
            multiple
            className="hidden"
            onChange={handleFileInput}
          />
          <button
            type="button"
            disabled={isUploading}
            onClick={() => fileInputRef.current?.click()}
            title="Upload PDF or TXT document"
            className="font-ui inline-flex items-center justify-center gap-1 rounded-lg border border-[#E6E4DF] bg-white px-2.5 py-1.5 text-[12px] font-medium text-[#52525B] hover:border-[#D6D3CC] hover:text-[#18181B] transition-colors cursor-pointer disabled:opacity-50"
          >
            {isUploading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[#1D4ED8]" />
            ) : (
              <Upload className="h-3.5 w-3.5" />
            )}
            <span>Add PDF</span>
          </button>
        </div>

        {activeIngestStep >= 0 && (
          <div
            ref={stepperRef}
            className="rounded-lg border border-[#E6E4DF] bg-white px-2.5 py-1.5 space-y-1"
          >
            <div className="flex items-center justify-between text-[10.5px]">
              {INGESTION_STAGES.map((label, idx) => (
                <span
                  key={label}
                  className={cn(
                    "transition-colors",
                    idx < activeIngestStep
                      ? "font-medium text-[#166534]"
                      : idx === activeIngestStep
                        ? "font-medium text-[#1D4ED8]"
                        : "text-[#78716C]",
                  )}
                >
                  {label}
                </span>
              ))}
            </div>
            <div className="h-1 w-full overflow-hidden rounded-full bg-[#ECEAE4]">
              <div
                data-ingest-fill
                style={{ transform: "scaleX(0.2)", transformOrigin: "left center" }}
                className={cn(
                  "h-full w-full rounded-full",
                  activeIngestStep === 3 ? "bg-[#166534]" : "bg-[#1D4ED8]",
                )}
              />
            </div>
          </div>
        )}

        {uploadMessage && activeIngestStep < 0 && (
          <div className="rounded-lg border border-[#E6E4DF] bg-[#F0FDF4] px-2.5 py-1 text-[11px] text-[#166534]">
            {uploadMessage}
          </div>
        )}
        {uploadError && (
          <div className="rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-2.5 py-1 text-[11px] text-[#991B1B]">
            {uploadError}
          </div>
        )}
      </div>

      {/* Scrollable Navigation: Quick Filter + Recent Chats + Knowledge Base */}
      <div className="flex-1 overflow-y-auto px-2 pb-3 space-y-3">
        <div className="px-1">
          <div className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2.5 h-3 w-3 text-[#78716C]" />
            <input
              type="text"
              value={railFilter}
              onChange={(e) => setRailFilter(e.target.value)}
              placeholder="Filter docs & chats..."
              aria-label="Filter documents and chat history"
              className="font-ui h-7 w-full rounded-lg border border-[#E6E4DF] bg-white/80 pl-7 pr-6 text-[11.5px] text-[#18181B] placeholder:text-[#78716C] focus:border-[#1D4ED8] focus:bg-white focus:outline-none transition-colors"
            />
            {railFilter && (
              <button
                type="button"
                onClick={() => setRailFilter("")}
                aria-label="Clear filter"
                className="absolute right-1.5 flex h-4 w-4 items-center justify-center rounded text-[#78716C] hover:text-[#18181B] cursor-pointer"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>

        {/* Recent Chats History Section */}
        <Collapsible open={historyOpen} onOpenChange={setHistoryOpen}>
          <CollapsibleTrigger className="w-full px-2 py-1 text-[11.5px] font-medium text-[#78716C] hover:bg-transparent hover:text-[#18181B]">
            <History className="h-3 w-3 shrink-0" />
            <span className="flex-1">
              Recent Chats ({normalizedFilter ? `${filteredSessions.length}/${sessions.length}` : sessions.length})
            </span>
            <CollapsibleIndicator />
          </CollapsibleTrigger>

          <CollapsiblePanel>
            <div className="mt-0.5 space-y-0.5">
              {filteredSessions.length === 0 ? (
                <p className="px-2.5 py-1.5 text-[11.5px] text-[#78716C]">
                  {normalizedFilter
                    ? "No matching conversations"
                    : "Your conversations appear here"}
                </p>
              ) : (
                filteredSessions.map((sess) => {
                  const isCurrent = sess.id === activeSessionId;
                  return (
                    <div
                      key={sess.id}
                      className={cn(
                        "group relative flex items-center gap-1.5 rounded-md px-2 py-1.5 text-[12px] transition-colors",
                        isCurrent
                          ? "bg-[#EFF6FF] text-[#1D4ED8] font-medium"
                          : "text-[#52525B] hover:bg-white hover:text-[#18181B]",
                      )}
                    >
                      {isCurrent && (
                        <motion.span
                          layoutId="active-session-spine"
                          transition={SPRING_LAYOUT}
                          className="absolute left-0 top-1.5 bottom-1.5 w-[2.5px] rounded-r-full bg-[#1D4ED8]"
                        />
                      )}
                      <button
                        type="button"
                        onClick={() => onSelectSession(sess.id)}
                        className="flex min-w-0 flex-1 items-center gap-1.5 pl-0.5 text-left cursor-pointer"
                      >
                        <MessageSquare className="h-3 w-3 shrink-0 opacity-65" />
                        <span className="truncate">{sess.title}</span>
                      </button>

                      <button
                        type="button"
                        onClick={() => onDeleteSession(sess.id)}
                        title="Delete chat history"
                        className="shrink-0 rounded p-0.5 text-[#78716C] opacity-0 group-hover:opacity-100 hover:text-[#991B1B] transition-opacity cursor-pointer"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </CollapsiblePanel>
        </Collapsible>

        {/* Knowledge Base Section (click row to open full PDF/TXT viewer) */}
        <Collapsible open={docsOpen} onOpenChange={setDocsOpen}>
          <div className="flex items-center justify-between pr-1">
            <CollapsibleTrigger className="w-full px-2 py-1 text-[11.5px] font-medium text-[#78716C] hover:bg-transparent hover:text-[#18181B]">
              <FileText className="h-3 w-3 shrink-0" />
              <span className="flex-1">
                Knowledge Base ({normalizedFilter ? `${filteredDocuments.length}/${documents.length}` : documents.length})
              </span>
              <CollapsibleIndicator />
            </CollapsibleTrigger>
            {selectedDocIds.length > 0 && (
              <button
                type="button"
                onClick={onClearDocFilter}
                className="shrink-0 text-[11px] font-medium text-[#1D4ED8] hover:underline cursor-pointer"
              >
                Reset ({selectedDocIds.length})
              </button>
            )}
          </div>

          <CollapsiblePanel>
            <div ref={docListRef} className="mt-0.5 space-y-0.5">
              {filteredDocuments.length === 0 ? (
                <p className="px-2.5 py-2 text-[11.5px] text-[#78716C]">
                  {isLoadingDocs
                    ? "Loading sources..."
                    : normalizedFilter
                      ? "No matching documents"
                      : "Drop a PDF or TXT anywhere"}
                </p>
              ) : (
                filteredDocuments.map((doc) => {
                  const langLabel =
                    LANG_LABEL_MAP[doc.language?.toLowerCase()] ??
                    (doc.language || "EN").toUpperCase();
                  const isScoped = selectedDocIds.includes(doc.id);
                  const isDeleting = deletingDocId === doc.id;
                  const humanTitle = formatDocTitle(doc.filename);

                  return (
                    <div
                      key={doc.id}
                      className={cn(
                        "group flex items-center gap-1.5 rounded-md px-2 py-1.5 transition-colors",
                        isScoped
                          ? "bg-[#EFF6FF] text-[#1D4ED8]"
                          : "hover:bg-white text-[#18181B]",
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => onToggleDocFilter(doc.id)}
                        title={
                          isScoped
                            ? "Unscope document from search"
                            : "Scope search to this document"
                        }
                        className={cn(
                          "shrink-0 transition-opacity cursor-pointer",
                          isScoped
                            ? "opacity-100 text-[#1D4ED8]"
                            : "opacity-0 group-hover:opacity-100 text-[#78716C] hover:text-[#1D4ED8]",
                        )}
                      >
                        {isScoped ? (
                          <CheckSquare className="h-3.5 w-3.5" />
                        ) : (
                          <Square className="h-3.5 w-3.5" />
                        )}
                      </button>

                      <button
                        type="button"
                        onClick={() => onOpenDocument(doc)}
                        title={`Open ${doc.filename} (${doc.page_count} pages)`}
                        className="flex min-w-0 flex-1 items-center justify-between gap-2 text-left cursor-pointer"
                      >
                        <span
                          className={cn(
                            "truncate text-[12px]",
                            isScoped ? "font-medium text-[#1D4ED8]" : "text-[#18181B]",
                          )}
                        >
                          {humanTitle}
                        </span>
                        <span className="shrink-0 font-mono text-[10px] text-[#78716C] tabular-nums">
                          {langLabel} · {doc.page_count}p
                        </span>
                      </button>

                      <button
                        type="button"
                        disabled={isDeleting}
                        onClick={() => onDeleteDocument(doc.id)}
                        title={`Delete ${humanTitle}`}
                        className="shrink-0 rounded p-0.5 text-[#78716C] opacity-0 group-hover:opacity-100 hover:text-[#991B1B] transition-opacity cursor-pointer disabled:opacity-50"
                      >
                        {isDeleting ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Trash2 className="h-3 w-3" />
                        )}
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </CollapsiblePanel>
        </Collapsible>
      </div>

      <div className="border-t border-[#E6E4DF]/70 px-3 py-2 text-[10.5px] text-[#78716C]">
        Click a title to view PDF · Check to scope
      </div>
    </aside>
  );
}
