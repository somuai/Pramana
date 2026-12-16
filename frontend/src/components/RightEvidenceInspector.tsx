import * as React from "react";
import NumberFlow from "@number-flow/react";
import { useGSAP } from "@gsap/react";
import gsap from "gsap";
import { motion } from "motion/react";
import {
  Activity,
  BookOpen,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileCheck2,
  PanelRightClose,
} from "lucide-react";
import {
  VantaTabs,
  VantaTabsList,
  VantaTabsPanel,
  VantaTabsTab,
} from "@/components/ui/vanta-tabs";
import { EASE_OUT } from "@/lib/core-motion";
import { formatDocTitle } from "@/lib/formatDocTitle";
import { cn } from "@/lib/utils";
import type { CitationChunk, PipelineTelemetry } from "@/types/pramana";

gsap.registerPlugin(useGSAP);

export type InspectorTab = "evidence" | "telemetry";

export interface RightEvidenceInspectorProps {
  citations: CitationChunk[];
  telemetry: PipelineTelemetry | null;
  activeTab: InspectorTab;
  activeChunkId: string | null;
  onTabChange: (tab: InspectorTab) => void;
  onSelectChunk: (chunkId: string) => void;
  onOpenDocumentPage?: (docId: string, docName: string, pageNumber: number) => void;
  onClose?: () => void;
}

export function RightEvidenceInspector({
  citations,
  telemetry,
  activeTab,
  activeChunkId,
  onTabChange,
  onSelectChunk,
  onOpenDocumentPage,
  onClose,
}: RightEvidenceInspectorProps) {
  const evidenceContainerRef = React.useRef<HTMLDivElement | null>(null);
  const telemetryContainerRef = React.useRef<HTMLDivElement | null>(null);
  const cardRefs = React.useRef<Record<string, HTMLDivElement | null>>({});
  const [expandedChunks, setExpandedChunks] = React.useState<Record<string, boolean>>({});

  const toggleChunkExpand = (chunkId: string) => {
    setExpandedChunks((prev) => ({ ...prev, [chunkId]: !prev[chunkId] }));
  };

  // Scroll + 650ms GSAP cobalt border/tint spotlight pulse when clicking inline [1] citation
  useGSAP(
    () => {
      if (!activeChunkId || activeTab !== "evidence") return;
      const node = cardRefs.current[activeChunkId];
      if (!node) return;
      node.scrollIntoView({ behavior: "smooth", block: "center" });

      gsap.fromTo(
        node,
        {
          borderColor: "#1D4ED8",
          backgroundColor: "#EFF6FF",
        },
        {
          borderColor: "#1D4ED8",
          backgroundColor: "#FFFFFF",
          duration: 0.65,
          ease: "power2.out",
          clearProps: "backgroundColor",
        },
      );
    },
    { scope: evidenceContainerRef, dependencies: [activeChunkId, activeTab] },
  );

  // Staggered left-to-right scaleX reveal for Latency Waterfall whenever Telemetry opens or updates
  useGSAP(
    () => {
      if (!telemetry || activeTab !== "telemetry") return;
      const bars = gsap.utils.toArray<HTMLElement>("[data-waterfall-bar]");
      if (bars.length === 0) return;

      gsap.fromTo(
        bars,
        { scaleX: 0 },
        {
          scaleX: 1,
          duration: 0.35,
          stagger: 0.055,
          ease: "power2.out",
          transformOrigin: "left center",
        },
      );
    },
    {
      scope: telemetryContainerRef,
      dependencies: [
        activeTab,
        telemetry?.request_id,
        telemetry?.total_ms,
        telemetry?.pipeline_mode,
      ],
    },
  );

  const totalMs = Math.max(telemetry?.total_ms ?? 0, 1);
  const waterfallBars = telemetry
    ? [
        {
          label: "Retrieval (Embed + Hybrid)",
          ms: telemetry.retrieval_ms,
          tone: "bg-[#78716C]",
        },
        {
          label: "Cross-Encoder Rerank",
          ms: telemetry.rerank_ms,
          tone: "bg-[#52525B]",
        },
        {
          label: "TTFT (First OpenUI Token)",
          ms: telemetry.ttft_ms,
          tone: "bg-[#1D4ED8]",
        },
        {
          label: "TTFA (First Voice Audio)",
          ms: telemetry.ttfa_ms,
          tone: "bg-[#166534]",
        },
        {
          label: "Total End-to-End",
          ms: telemetry.total_ms,
          tone: telemetry.abstained ? "bg-[#92400E]" : "bg-[#18181B]",
        },
      ]
    : [];

  return (
    <aside className="flex h-full w-[340px] shrink-0 flex-col border-l border-[#E6E4DF] bg-[#F7F6F3]">
      <VantaTabs
        variant="underline"
        value={activeTab}
        onValueChange={(val) => onTabChange(val as InspectorTab)}
        className="flex h-full flex-col"
      >
        {/* VantaUI Gliding Underline Tabs */}
        <div className="flex items-center border-b border-[rgba(24,24,27,0.08)] px-2 pt-1">
          <VantaTabsList className="font-ui grid flex-1 grid-cols-2 border-b-0">
            <VantaTabsTab value="evidence">
              <BookOpen className="h-3.5 w-3.5" />
              <span>Sources ({citations.length})</span>
            </VantaTabsTab>

            <VantaTabsTab value="telemetry">
              <Activity className="h-3.5 w-3.5" />
              <span>Telemetry</span>
            </VantaTabsTab>
          </VantaTabsList>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              title="Hide inspector"
              aria-label="Hide inspector"
              className="ml-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[#78716C] hover:bg-[#ECEAE4] hover:text-[#18181B] transition-colors cursor-pointer"
            >
              <PanelRightClose className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Tab 1: Source Evidence Cards */}
        <VantaTabsPanel
          ref={evidenceContainerRef}
          value="evidence"
          className="flex-1 overflow-y-auto p-3 space-y-2.5 focus:outline-none"
        >
          {citations.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[#E6E4DF] bg-white p-6 text-center space-y-1.5">
              <FileCheck2 className="mx-auto h-5 w-5 text-[#78716C]" />
              <p className="text-[12.5px] font-medium text-[#18181B]">
                No retrieved sources yet
              </p>
              <p className="text-[11.5px] leading-relaxed text-[#78716C]">
                Submit a query or click any inline [1] citation pill to inspect
                document evidence and ranking metrics.
              </p>
            </div>
          ) : (
            citations.map((chunk, idx) => {
              const isHighlighted = chunk.chunk_id === activeChunkId;
              const humanTitle = formatDocTitle(chunk.doc_name);
              const isExpanded = Boolean(expandedChunks[chunk.chunk_id]);
              const isLong = chunk.content.length > 220;
              const relevancePct = Math.max(
                8,
                Math.min(100, Math.round(chunk.rerank_score * 100)),
              );

              return (
                <motion.div
                  key={chunk.chunk_id}
                  initial={{ opacity: 0, y: 5 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{
                    duration: 0.16,
                    delay: Math.min(idx * 0.035, 0.14),
                    ease: EASE_OUT,
                  }}
                  data-chunk-id={chunk.chunk_id}
                  ref={(el) => {
                    cardRefs.current[chunk.chunk_id] = el;
                  }}
                  onClick={() => onSelectChunk(chunk.chunk_id)}
                  className={cn(
                    "rounded-xl border p-3.5 space-y-2.5 bg-white transition-colors cursor-pointer",
                    isHighlighted
                      ? "border-[#1D4ED8] bg-[#EFF6FF]/40"
                      : "border-[#E6E4DF] hover:border-[#D6D3CC]",
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={cn(
                            "inline-flex h-4 min-w-4 items-center justify-center rounded px-1 text-[10.5px] font-medium",
                            isHighlighted
                              ? "bg-[#1D4ED8] text-white"
                              : "bg-[#EFF6FF] text-[#1D4ED8]",
                          )}
                        >
                          {idx + 1}
                        </span>
                        <span
                          title={chunk.doc_name}
                          className="truncate text-[13px] font-medium text-[#18181B]"
                        >
                          {humanTitle}
                        </span>
                      </div>
                      <div className="mt-0.5 truncate text-[11.5px] text-[#78716C]">
                        {chunk.section_title || "Document Excerpt"}
                      </div>
                    </div>

                    <div className="flex shrink-0 items-center gap-1.5">
                      {onOpenDocumentPage && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenDocumentPage(
                              chunk.document_id,
                              chunk.doc_name,
                              chunk.page_number,
                            );
                          }}
                          title={`Open ${chunk.doc_name} at page ${chunk.page_number}`}
                          className="inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[11px] font-medium text-[#1D4ED8] hover:bg-[#EFF6FF] transition-colors cursor-pointer"
                        >
                          <span>p. {chunk.page_number}</span>
                          <ExternalLink className="h-2.5 w-2.5" />
                        </button>
                      )}
                      {!onOpenDocumentPage && (
                        <span className="text-[11.5px] text-[#52525B]">
                          p. {chunk.page_number}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="space-y-1">
                    <p
                      className={cn(
                        "text-[12.5px] leading-[1.6] text-[#52525B] whitespace-pre-wrap",
                        !isExpanded && "line-clamp-5",
                      )}
                    >
                      {chunk.content}
                    </p>
                    {isLong && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleChunkExpand(chunk.chunk_id);
                        }}
                        className="inline-flex items-center gap-0.5 text-[11px] font-medium text-[#78716C] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                      >
                        {isExpanded ? (
                          <>
                            <span>Show less</span>
                            <ChevronUp className="h-3 w-3" />
                          </>
                        ) : (
                          <>
                            <span>Read full excerpt</span>
                            <ChevronDown className="h-3 w-3" />
                          </>
                        )}
                      </button>
                    )}
                  </div>

                  {/* Relevance hairline + strictly restricted numeric telemetry footer */}
                  <div className="space-y-1.5 border-t border-[#E6E4DF] pt-2">
                    <div className="h-[2px] w-full overflow-hidden rounded-full bg-[#F1EFEA]">
                      <div
                        style={{ width: `${relevancePct}%` }}
                        className={cn(
                          "h-full rounded-full transition-all duration-300",
                          isHighlighted || idx === 0
                            ? "bg-[#1D4ED8]"
                            : "bg-[#78716C]/70",
                        )}
                      />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10.5px] text-[#78716C] tabular-nums">
                      <span>
                        D {chunk.dense_rank !== null ? `#${chunk.dense_rank}` : "—"} ·
                        L {chunk.lexical_rank !== null ? `#${chunk.lexical_rank}` : "—"}
                      </span>
                      <span>
                        RRF {chunk.rrf_score.toFixed(4)} ·{" "}
                        <span className="text-[#18181B] font-medium">
                          {chunk.rerank_score.toFixed(3)}
                        </span>
                      </span>
                    </div>
                  </div>
                </motion.div>
              );
            })
          )}
        </VantaTabsPanel>

        {/* Tab 2: Live Latency Waterfall & NumberFlow Counters */}
        <VantaTabsPanel
          ref={telemetryContainerRef}
          value="telemetry"
          className="flex-1 overflow-y-auto p-3 space-y-3 focus:outline-none"
        >
          {!telemetry ? (
            <div className="rounded-xl border border-dashed border-[#E6E4DF] bg-white p-6 text-center space-y-1.5">
              <Activity className="mx-auto h-5 w-5 text-[#78716C]" />
              <p className="text-[12.5px] font-medium text-[#18181B]">
                No telemetry recorded
              </p>
              <p className="text-[11.5px] leading-relaxed text-[#78716C]">
                Run a query to inspect the latency waterfall, dynamic batching,
                cache tier, and USD cost.
              </p>
            </div>
          ) : (
            <>
              {/* Execution Summary Header */}
              <div className="rounded-xl border border-[#E6E4DF] bg-white p-3.5 space-y-2">
                <div className="flex items-center justify-between text-[12px]">
                  <span className="font-medium text-[#18181B]">
                    Execution Profile
                  </span>
                  <span className="text-[#52525B] capitalize">
                    {telemetry.pipeline_mode} ·{" "}
                    {telemetry.cache_tier
                      ? telemetry.cache_tier === "tier1_exact"
                        ? "Tier-1 Exact"
                        : "Tier-2 Semantic"
                      : telemetry.abstained
                        ? "Abstained"
                        : "Cold Miss"}
                  </span>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[11.5px] text-[#78716C]">
                  <span className="break-words">
                    {telemetry.provider} · {telemetry.model_id}
                    {telemetry.routing_reason ? ` · ${telemetry.routing_reason}` : ""}
                  </span>
                  <span className="shrink-0 font-mono text-[11px] tabular-nums text-[#52525B]">
                    v{telemetry.corpus_version} · {telemetry.detected_lang.toUpperCase()}
                  </span>
                </div>
              </div>

              {/* GSAP Waterfall Card */}
              <div className="rounded-xl border border-[#E6E4DF] bg-white p-3.5 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-[12px] font-medium text-[#18181B]">
                    Latency Waterfall
                  </span>
                  <span className="font-mono text-[13px] font-medium text-[#18181B] tabular-nums">
                    <NumberFlow
                      value={telemetry.total_ms}
                      format={{ maximumFractionDigits: 1 }}
                    />{" "}
                    ms
                  </span>
                </div>

                <div className="space-y-2.5">
                  {waterfallBars.map((item) => {
                    const pct =
                      item.ms !== null && item.ms !== undefined
                        ? Math.max(3, Math.min(100, (item.ms / totalMs) * 100))
                        : 0;
                    return (
                      <div key={item.label} className="space-y-1">
                        <div className="flex items-center justify-between text-[11.5px]">
                          <span className="text-[#52525B]">{item.label}</span>
                          <span className="font-mono text-[11px] text-[#18181B] tabular-nums">
                            {item.ms === null || item.ms === undefined ? (
                              "—"
                            ) : (
                              <>
                                <NumberFlow
                                  value={item.ms}
                                  format={{ maximumFractionDigits: 1 }}
                                />{" "}
                                ms
                              </>
                            )}
                          </span>
                        </div>
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#ECEAE4]">
                          <div
                            data-waterfall-bar
                            style={{
                              width: `${pct}%`,
                              transformOrigin: "left center",
                            }}
                            className={cn("h-full rounded-full", item.tone)}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* NumberFlow Counters Grid */}
              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded-xl border border-[#E6E4DF] bg-white p-3 space-y-1">
                  <div className="text-[11px] text-[#78716C]">Batch Size</div>
                  <div className="font-mono text-[16px] font-medium text-[#18181B] tabular-nums">
                    <NumberFlow value={telemetry.batch_size} />
                  </div>
                </div>

                <div className="rounded-xl border border-[#E6E4DF] bg-white p-3 space-y-1">
                  <div className="text-[11px] text-[#78716C]">Queue Wait</div>
                  <div className="font-mono text-[16px] font-medium text-[#18181B] tabular-nums">
                    <NumberFlow
                      value={telemetry.queue_wait_ms}
                      format={{ maximumFractionDigits: 1 }}
                    />{" "}
                    <span className="text-[11px] font-normal text-[#78716C]">ms</span>
                  </div>
                </div>

                <div className="rounded-xl border border-[#E6E4DF] bg-white p-3 space-y-1">
                  <div className="text-[11px] text-[#78716C]">Tokens In / Out</div>
                  <div className="font-mono text-[14px] font-medium text-[#18181B] tabular-nums">
                    <NumberFlow value={telemetry.tokens_in} /> /{" "}
                    <NumberFlow value={telemetry.tokens_out} />
                  </div>
                </div>

                <div className="rounded-xl border border-[#E6E4DF] bg-white p-3 space-y-1">
                  <div className="text-[11px] text-[#78716C]">Est. Cost (USD)</div>
                  <div className="font-mono text-[15px] font-medium text-[#18181B] tabular-nums">
                    $
                    <NumberFlow
                      value={telemetry.estimated_usd}
                      format={{
                        minimumFractionDigits: 4,
                        maximumFractionDigits: 5,
                      }}
                    />
                  </div>
                </div>
              </div>

              <div className="truncate px-1 font-mono text-[10.5px] text-[#78716C] tabular-nums">
                {telemetry.request_id}
              </div>

              {telemetry.rewritten_query && (
                <div className="rounded-xl border border-[#E6E4DF] bg-white p-3 space-y-1 text-[11.5px]">
                  <div className="font-medium text-[#18181B]">
                    Contextual Query Rewrite
                  </div>
                  <p className="text-[#52525B] leading-relaxed">
                    {telemetry.rewritten_query}
                  </p>
                </div>
              )}
            </>
          )}
        </VantaTabsPanel>
      </VantaTabs>
    </aside>
  );
}
