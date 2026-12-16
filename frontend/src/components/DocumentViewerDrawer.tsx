import * as React from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileText,
  Loader2,
  Search,
  X,
} from "lucide-react";
import { fetchDocumentText } from "@/lib/api";
import { SPRING_LAYOUT, useReducedMotionSafe } from "@/lib/core-motion";
import { formatDocTitle } from "@/lib/formatDocTitle";
import type { DocumentItem } from "@/types/pramana";

export interface DocumentViewerDrawerProps {
  document: DocumentItem | null;
  missingDocRef?: { docName: string; pageNumber: number } | null;
  pageNumber: number;
  searchQuery?: string;
  onPageChange: (page: number) => void;
  onClose: () => void;
}

function renderHighlightedText(text: string, query: string): React.ReactNode {
  const needle = query.trim();
  if (!needle) return text;
  const escaped = needle.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const parts = text.split(new RegExp(`(${escaped})`, "gi"));
  return parts.map((part, idx) =>
    part.toLowerCase() === needle.toLowerCase() ? (
      <mark
        key={idx}
        className="rounded bg-[#EFF6FF] px-0.5 text-[#1D4ED8] font-medium"
      >
        {part}
      </mark>
    ) : (
      <React.Fragment key={idx}>{part}</React.Fragment>
    ),
  );
}

export function DocumentViewerDrawer({
  document: doc,
  missingDocRef = null,
  pageNumber,
  searchQuery = "",
  onPageChange,
  onClose,
}: DocumentViewerDrawerProps) {
  const reduce = useReducedMotionSafe();
  const [pageInput, setPageInput] = React.useState(String(pageNumber));
  const [textQuery, setTextQuery] = React.useState(searchQuery);
  const [txtContent, setTxtContent] = React.useState<string | null>(null);
  const [txtLoading, setTxtLoading] = React.useState(false);
  const [txtError, setTxtError] = React.useState<string | null>(null);
  const [pdfNotFound, setPdfNotFound] = React.useState(false);

  React.useEffect(() => {
    setPageInput(String(pageNumber));
  }, [pageNumber]);

  React.useEffect(() => {
    setTextQuery(searchQuery);
  }, [searchQuery]);

  React.useEffect(() => {
    if (!doc && !missingDocRef) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doc, missingDocRef, onClose]);

  const isPdf = Boolean(
    doc &&
      (doc.file_type.toLowerCase() === "pdf" ||
        doc.filename.toLowerCase().endsWith(".pdf")),
  );

  React.useEffect(() => {
    setPdfNotFound(false);
    if (!doc || !isPdf) return;
    let cancelled = false;
    void fetch(`/api/documents/${encodeURIComponent(doc.id)}/file`, {
      method: "HEAD",
    })
      .then((res) => {
        if (!cancelled && res.status === 404) {
          setPdfNotFound(true);
        }
      })
      .catch(() => {
        // Ignore offline/network race; iframe handles transient failures
      });
    return () => {
      cancelled = true;
    };
  }, [doc, isPdf]);

  React.useEffect(() => {
    if (!doc || isPdf) {
      setTxtContent(null);
      setTxtError(null);
      return;
    }
    let cancelled = false;
    setTxtLoading(true);
    setTxtError(null);
    void fetchDocumentText(doc.id)
      .then((content) => {
        if (!cancelled) setTxtContent(content);
      })
      .catch((err) => {
        if (!cancelled) {
          setTxtError(
            err instanceof Error ? err.message : "Unable to load document.",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setTxtLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [doc, isPdf]);

  const totalPages = Math.max(1, doc?.page_count ?? 1);
  const clampedPage = Math.max(1, Math.min(totalPages, pageNumber));

  const commitPageInput = (e: React.FormEvent) => {
    e.preventDefault();
    const parsed = Number.parseInt(pageInput, 10);
    if (!Number.isNaN(parsed)) {
      onPageChange(Math.max(1, Math.min(totalPages, parsed)));
    }
  };

  const fileUrl = doc
    ? `/api/documents/${encodeURIComponent(doc.id)}/file`
    : "";
  const pdfIframeSrc = doc
    ? `${fileUrl}#page=${clampedPage}&view=FitH`
    : "";

  const displayName = doc?.filename || missingDocRef?.docName || "";
  const isUnavailable = Boolean(missingDocRef && !doc) || pdfNotFound;

  return (
    <AnimatePresence>
      {(doc || missingDocRef) && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={onClose}
            className="fixed inset-0 bg-[#18181B]/20 backdrop-blur-[1px]"
          />

          <motion.section
            role="dialog"
            aria-label={`Document Viewer: ${formatDocTitle(displayName)}`}
            initial={reduce ? { opacity: 0 } : { opacity: 0, x: 28 }}
            animate={{ opacity: 1, x: 0 }}
            exit={reduce ? { opacity: 0 } : { opacity: 0, x: 28 }}
            transition={reduce ? { duration: 0 } : SPRING_LAYOUT}
            className="relative z-10 flex h-full w-full max-w-[740px] flex-col border-l border-[#E6E4DF] bg-white"
          >
            {/* Header */}
            <header className="font-ui flex items-center justify-between gap-3 border-b border-[#E6E4DF] bg-[#FAF9F7] px-5 py-3">
              <div className="min-w-0 flex items-center gap-2.5">
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[#E6E4DF] bg-white text-[#1D4ED8]">
                  <FileText className="h-3.5 w-3.5" />
                </span>
                <div className="min-w-0">
                  <h2
                    title={displayName}
                    className="truncate text-[13.5px] font-medium text-[#18181B]"
                  >
                    {formatDocTitle(displayName)}
                  </h2>
                  <p className="font-mono text-[11px] text-[#78716C] tabular-nums">
                    {isUnavailable
                      ? `${displayName} · Removed from corpus`
                      : `${displayName} · ${doc?.page_count ?? 1} page${(doc?.page_count ?? 1) === 1 ? "" : "s"}`}
                  </p>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-2">
                {doc && !isUnavailable && isPdf ? (
                  <form
                    onSubmit={commitPageInput}
                    className="inline-flex items-center gap-1 rounded-lg border border-[#E6E4DF] bg-white px-1.5 py-1 text-[12px] text-[#52525B]"
                  >
                    <button
                      type="button"
                      disabled={clampedPage <= 1}
                      onClick={() => onPageChange(Math.max(1, clampedPage - 1))}
                      className="rounded p-0.5 hover:bg-[#F7F6F3] disabled:opacity-40 cursor-pointer"
                      title="Previous page"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <span className="text-[11px] text-[#78716C]">p.</span>
                    <input
                      type="text"
                      inputMode="numeric"
                      aria-label="Page number"
                      value={pageInput}
                      onChange={(e) => setPageInput(e.target.value)}
                      onBlur={commitPageInput}
                      className="w-9 text-center font-mono text-[12px] text-[#18181B] tabular-nums focus:outline-none"
                    />
                    <span className="font-mono text-[11px] text-[#78716C] tabular-nums">
                      / {totalPages}
                    </span>
                    <button
                      type="button"
                      disabled={clampedPage >= totalPages}
                      onClick={() =>
                        onPageChange(Math.min(totalPages, clampedPage + 1))
                      }
                      className="rounded p-0.5 hover:bg-[#F7F6F3] disabled:opacity-40 cursor-pointer"
                      title="Next page"
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                  </form>
                ) : doc && !isUnavailable ? (
                  <div className="relative flex items-center">
                    <Search className="pointer-events-none absolute left-2.5 h-3 w-3 text-[#78716C]" />
                    <input
                      type="search"
                      value={textQuery}
                      onChange={(e) => setTextQuery(e.target.value)}
                      placeholder="Find in text..."
                      className="h-7 w-40 rounded-lg border border-[#E6E4DF] bg-white pl-7 pr-2 text-[12px] text-[#18181B] placeholder:text-[#78716C] focus:border-[#1D4ED8] focus:outline-none"
                    />
                  </div>
                ) : null}

                {doc && !isUnavailable && (
                  <a
                    href={isPdf ? pdfIframeSrc : fileUrl}
                    target="_blank"
                    rel="noreferrer"
                    title="Open raw document in browser tab"
                    className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[#E6E4DF] bg-white text-[#52525B] hover:border-[#D6D3CC] hover:text-[#18181B] transition-colors"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                  </a>
                )}

                <button
                  type="button"
                  onClick={onClose}
                  aria-label="Close document viewer"
                  className="inline-flex h-7 w-7 items-center justify-center rounded-lg border border-[#E6E4DF] bg-white text-[#52525B] hover:border-[#D6D3CC] hover:text-[#18181B] transition-colors cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            </header>

            {/* Body */}
            <div className="flex-1 overflow-hidden bg-[#FAF9F7]">
              {isUnavailable ? (
                <div className="flex h-full items-center justify-center p-8">
                  <div className="max-w-md rounded-xl border border-[#FDE68A] bg-[#FFFBEB] p-5 text-[#92400E] space-y-2">
                    <div className="flex items-center gap-2 text-[13.5px] font-medium">
                      <AlertTriangle className="h-4 w-4 shrink-0" />
                      <span>Source document is no longer in the knowledge base</span>
                    </div>
                    <p className="text-[13px] leading-relaxed">
                      <span className="font-medium">
                        {formatDocTitle(displayName)}
                      </span>{" "}
                      {(missingDocRef?.pageNumber || pageNumber) > 0
                        ? `(p. ${missingDocRef?.pageNumber ?? pageNumber}) `
                        : ""}
                      was removed after this conversation turn was recorded.
                      Retrieved excerpt quotes remain visible in the Sources
                      inspector.
                    </p>
                  </div>
                </div>
              ) : isPdf ? (
                <iframe
                  key={pdfIframeSrc}
                  title={displayName}
                  src={pdfIframeSrc}
                  className="h-full w-full border-0 bg-white"
                />
              ) : txtLoading ? (
                <div className="flex h-full items-center justify-center gap-2 text-[13px] text-[#78716C]">
                  <Loader2 className="h-4 w-4 animate-spin text-[#1D4ED8]" />
                  <span>Loading document...</span>
                </div>
              ) : txtError ? (
                <div className="p-6 text-[13px] text-[#991B1B]">{txtError}</div>
              ) : (
                <div className="h-full overflow-y-auto bg-white px-8 py-6">
                  <pre className="mx-auto max-w-[640px] whitespace-pre-wrap font-ui text-[13.5px] leading-[1.7] text-[#18181B]">
                    {renderHighlightedText(txtContent ?? "", textQuery)}
                  </pre>
                </div>
              )}
            </div>
          </motion.section>
        </div>
      )}
    </AnimatePresence>
  );
}
