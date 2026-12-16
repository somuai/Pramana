import * as React from "react";
import { Renderer } from "@openuidev/react-lang";
import { AnimatePresence, motion } from "motion/react";
import {
  AlertCircle,
  ArrowUp,
  ArrowUpRight,
  BookOpen,
  Check,
  Copy,
  Lightbulb,
  Mic,
  MicOff,
  PanelRightOpen,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Square,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { ExecutionStepper } from "@/components/ExecutionStepper";
import { PramanaLogo } from "@/components/PramanaLogo";
import { EditorialTextReveal } from "@/components/motion/EditorialTextReveal";
import { ExpandBadge } from "@/components/ui/expand-badge";
import { Button } from "@/components/ui/primitives";
import {
  VantaTabs,
  VantaTabsList,
  VantaTabsTab,
} from "@/components/ui/vanta-tabs";
import { EASE_OUT } from "@/lib/core-motion";
import { formatDocTitle } from "@/lib/formatDocTitle";
import { cn } from "@/lib/utils";
import { CitationProvider } from "@/openui/citationContext";
import { parsePramanaCiteHref } from "@/openui/citationEnhancer";
import { adaptLegacyOpenUIIfNeeded } from "@/openui/legacyAdapter";
import { pramanaLibrary } from "@/openui/library";
import type { WsConnectionStatus } from "@/hooks/useChatWebSocket";
import type {
  ActiveProvider,
  ConversationTurn,
  DocumentItem,
  ModelPreference,
  PipelineMode,
  SupportedLang,
} from "@/types/pramana";

export interface CenterEditorialCanvasProps {
  turns: ConversationTurn[];
  selectedTurnId: string | null;
  activeChunkId: string | null;
  connectionStatus: WsConnectionStatus;
  activeProvider?: ActiveProvider;
  availableProviders?: ActiveProvider[];
  isStreaming: boolean;
  isPlayingAudio: boolean;
  isRecording: boolean;
  waveformBars: number[];
  activeClauseText: string | null;
  micError: string | null;
  lang: SupportedLang;
  pipelineMode: PipelineMode;
  modelPreference: ModelPreference;
  voiceEnabled: boolean;
  scopedDocuments: DocumentItem[];
  totalDocCount: number;
  inspectorOpen: boolean;
  onToggleInspector: () => void;
  onOpenSourcesForTurn: (turnId: string) => void;
  onToggleDocFilter: (docId: string) => void;
  onClearDocFilter: () => void;
  onChangeLang: (lang: SupportedLang) => void;
  onChangePipelineMode: (mode: PipelineMode) => void;
  onChangeModelPreference: (pref: ModelPreference) => void;
  onToggleVoiceEnabled: () => void;
  onSendQuery: (query: string) => void;
  onSpeakTurn: (turn: ConversationTurn) => void;
  onStartRecording: () => void;
  onStopAndSendRecording: () => void;
  onBargeIn: () => void;
  onSelectTurn: (turnId: string) => void;
  onCitationClick: (turnId: string, docName: string, pageNumber: number) => void;
  onClearTurns: () => void;
}

const LANG_OPTIONS: Array<{ value: SupportedLang; label: string }> = [
  { value: "auto", label: "Auto" },
  { value: "en", label: "EN" },
  { value: "hi", label: "हिं" },
  { value: "bn", label: "বা" },
];

type StarterTopic = "all" | "compliance" | "architecture" | "indic";

const STARTER_TOPICS: Array<{ value: StarterTopic; label: string }> = [
  { value: "all", label: "Featured" },
  { value: "compliance", label: "Compliance & NIST" },
  { value: "architecture", label: "Architecture & SLAs" },
  { value: "indic", label: "हिन्दी · বাংলা" },
];

const STARTER_PROMPTS: Array<{
  lang: SupportedLang;
  topic: Exclude<StarterTopic, "all">;
  category: string;
  query: string;
}> = [
  {
    lang: "en",
    topic: "compliance",
    category: "Access Control & MFA",
    query:
      "Compare standard SSO session lifetime versus privileged administrative sessions and mandatory MFA.",
  },
  {
    lang: "en",
    topic: "compliance",
    category: "NIST SP 800-53 · Control Comparison",
    query:
      "Compare NIST controls SC-7(4) and SC-7(5) in a structured compliance view with requirements and key differences.",
  },
  {
    lang: "en",
    topic: "architecture",
    category: "API Quotas & Uptime SLAs",
    query:
      "Build an executive breakdown of our API rate limits, burst quotas, and monthly uptime SLAs across all tiers.",
  },
  {
    lang: "en",
    topic: "architecture",
    category: "DR Targets · Tier-0 vs Tier-1",
    query:
      "Compare Tier-0 and Tier-1 disaster recovery RPO, RTO, and failover escalation policies.",
  },
  {
    lang: "hi",
    topic: "indic",
    category: "Hindi · Security Incident SOP",
    query:
      "सुरक्षा घटना (security incident) होने पर एस्केलेशन प्रक्रिया और समय सीमा क्या है?",
  },
  {
    lang: "bn",
    topic: "indic",
    category: "Bengali · Database JIT Access",
    query:
      "প্রোডাকশন ডাটাবেস অ্যাক্সেসের জন্য JIT অনুমোদন কত মিনিটের মধ্যে বাতিল হয় এবং কোন MFA বাধ্যতামূলক?",
  },
  {
    lang: "en",
    topic: "compliance",
    category: "Stage-1 Abstention · Out-of-Corpus",
    query: "What is the corporate cafeteria Friday sushi menu price?",
  },
];

function extractCopyableText(turn: ConversationTurn): string {
  const raw = turn.openuiText || "";
  // Extract quoted string literals cleanly from OpenUI DSL for human-readable clipboard copy
  const extracted: string[] = [];
  const lineRe =
    /(?:MarkDownRenderer|CardHeader|TextContent|Callout|AbstentionCallout)\(([\s\S]*?)\)\s*$/gm;
  let m: RegExpExecArray | null;
  while ((m = lineRe.exec(raw)) !== null) {
    const inner = m[1];
    const strMatches = inner.match(/"((?:[^"\\]|\\.)*)"/g);
    if (strMatches) {
      for (const literal of strMatches) {
        try {
          const decoded = JSON.parse(literal) as string;
          if (decoded.trim() && !/^(?:info|warning|neutral|secondary|primary)$/.test(decoded)) {
            extracted.push(decoded.trim());
          }
        } catch {
          // ignore malformed partial literal
        }
      }
    }
  }
  return extracted.length > 0 ? extracted.join("\n\n") : raw;
}

class OpenUIRenderBoundary extends React.Component<
  { fallbackText: string; children: React.ReactNode },
  { hasError: boolean }
> {
  constructor(props: { fallbackText: string; children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: { fallbackText: string }) {
    if (prevProps.fallbackText !== this.props.fallbackText && this.state.hasError) {
      this.setState({ hasError: false });
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <pre className="rounded-xl border border-[#E6E4DF] bg-[#FAF9F7] p-4 text-[13px] leading-relaxed text-[#52525B] whitespace-pre-wrap">
          {this.props.fallbackText}
        </pre>
      );
    }
    return this.props.children;
  }
}

export function CenterEditorialCanvas({
  turns,
  selectedTurnId,
  activeChunkId,
  connectionStatus,
  activeProvider,
  availableProviders,
  isStreaming,
  isPlayingAudio,
  isRecording,
  waveformBars,
  activeClauseText,
  micError,
  lang,
  pipelineMode,
  modelPreference,
  voiceEnabled,
  scopedDocuments,
  totalDocCount,
  inspectorOpen,
  onToggleInspector,
  onOpenSourcesForTurn,
  onToggleDocFilter,
  onClearDocFilter,
  onChangeLang,
  onChangePipelineMode,
  onChangeModelPreference,
  onToggleVoiceEnabled,
  onSendQuery,
  onSpeakTurn,
  onStartRecording,
  onStopAndSendRecording,
  onBargeIn,
  onSelectTurn,
  onCitationClick,
  onClearTurns,
}: CenterEditorialCanvasProps) {
  const [inputValue, setInputValue] = React.useState("");
  const [starterTopic, setStarterTopic] = React.useState<StarterTopic>("all");
  const [copiedTurnId, setCopiedTurnId] = React.useState<string | null>(null);
  const scrollContainerRef = React.useRef<HTMLDivElement | null>(null);
  const textareaRef = React.useRef<HTMLTextAreaElement | null>(null);

  const visibleStarters = React.useMemo(() => {
    if (starterTopic === "all") {
      return [
        STARTER_PROMPTS[0],
        STARTER_PROMPTS[2],
        STARTER_PROMPTS[4],
        STARTER_PROMPTS[6],
      ];
    }
    return STARTER_PROMPTS.filter((s) => s.topic === starterTopic).slice(0, 4);
  }, [starterTopic]);

  React.useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      e.preventDefault();
      textareaRef.current?.focus();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleCopyTurn = (turn: ConversationTurn) => {
    const text = extractCopyableText(turn);
    if (!text || typeof navigator === "undefined" || !navigator.clipboard) return;
    void navigator.clipboard.writeText(text).then(() => {
      setCopiedTurnId(turn.id);
      window.setTimeout(() => {
        setCopiedTurnId((prev) => (prev === turn.id ? null : prev));
      }, 1600);
    });
  };

  const latestTurn = turns.length > 0 ? turns[turns.length - 1] : null;
  const inspectedTurn =
    turns.find((t) => t.id === selectedTurnId) ?? latestTurn;

  React.useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [turns.length, latestTurn?.openuiText]);

  const handleSubmit = (e?: React.FormEvent) => {
    e?.preventDefault();
    const trimmed = inputValue.trim();
    if (!trimmed) return;
    if (isStreaming || isPlayingAudio) {
      onBargeIn();
    }
    onSendQuery(trimmed);
    setInputValue("");
  };

  const showBargeInStop = isStreaming || isPlayingAudio;
  const availableSet = React.useMemo(
    () =>
      new Set<ActiveProvider>(
        availableProviders && availableProviders.length > 0
          ? availableProviders
          : activeProvider
            ? [activeProvider]
            : ["mock"],
      ),
    [availableProviders, activeProvider],
  );
  const modelOptions: Array<{
    value: ModelPreference;
    label: string;
    title: string;
    available: boolean;
  }> = [
    {
      value: "auto",
      label: "Auto",
      title:
        "Auto routing: Gemini 3.5 Flash-Lite for Hindi/Bengali & comparisons · Amazon Nova 2 Lite for English compliance & long context",
      available: true,
    },
    {
      value: "bedrock",
      label: "Nova 2",
      title: "Amazon Nova 2 Lite (us.amazon.nova-2-lite-v1:0)",
      available: availableSet.has("bedrock"),
    },
    {
      value: "gemini",
      label: "Gemini 3.5",
      title: "Gemini 3.5 Flash-Lite",
      available: availableSet.has("gemini"),
    },
  ];
  const visibleModelOptions = modelOptions.filter((opt) => opt.available);

  return (
    <main className="relative flex h-full min-w-0 flex-1 flex-col bg-white">
      {/* Calm Header Bar — Model Selector, Pipeline Mode & Inspector Toggle */}
      <header className="border-b border-[#E6E4DF] bg-white px-8 py-2.5">
        <div className="mx-auto flex max-w-[700px] items-center justify-between gap-4">
          <div className="flex items-center gap-2.5 text-[12px] text-[#78716C]">
            {visibleModelOptions.length > 1 ? (
              <VantaTabs
                variant="segmented"
                value={modelPreference}
                onValueChange={(val) =>
                  onChangeModelPreference(val as ModelPreference)
                }
              >
                <VantaTabsList>
                  {visibleModelOptions.map((opt) => (
                    <VantaTabsTab
                      key={opt.value}
                      value={opt.value}
                      activeTone={opt.value === "auto" ? "cobalt" : "paper"}
                      title={opt.title}
                      className="px-2 py-0.5 text-[11px]"
                    >
                      {opt.label}
                    </VantaTabsTab>
                  ))}
                </VantaTabsList>
              </VantaTabs>
            ) : (
              <span>
                {activeProvider === "bedrock"
                  ? "Amazon Nova 2 Lite"
                  : activeProvider === "gemini"
                    ? "Gemini 3.5 Flash-Lite"
                    : "Mock Grounded Synthesizer"}
              </span>
            )}
            {connectionStatus !== "open" && (
              <>
                <span>·</span>
                <span className="text-[#92400E]">
                  {connectionStatus === "connecting"
                    ? "Connecting"
                    : "Reconnecting"}
                </span>
              </>
            )}
            {scopedDocuments.length > 0 && (
              <>
                <span>·</span>
                <span className="font-medium text-[#1D4ED8]">
                  Scoped ({scopedDocuments.length})
                </span>
              </>
            )}
          </div>

          <div className="font-ui flex items-center gap-2">
            <VantaTabs
              variant="segmented"
              value={pipelineMode}
              onValueChange={(val) =>
                onChangePipelineMode(val as PipelineMode)
              }
            >
              <VantaTabsList>
                {(["optimized", "baseline"] as const).map((mode) => (
                  <VantaTabsTab
                    key={mode}
                    value={mode}
                    activeTone={mode === "optimized" ? "cobalt" : "paper"}
                    className="px-2 py-0.5 text-[11px] capitalize"
                  >
                    {mode}
                  </VantaTabsTab>
                ))}
              </VantaTabsList>
            </VantaTabs>

            {turns.length > 0 && (
              <Button
                variant="ghost"
                size="sm"
                onClick={onClearTurns}
                className="h-7 px-2 text-[11.5px] text-[#78716C]"
              >
                <RotateCcw className="h-3 w-3" />
                New
              </Button>
            )}

            {!inspectorOpen && (
              <Button
                variant="ghost"
                size="sm"
                onClick={onToggleInspector}
                title="Open Sources & Telemetry inspector"
                className="h-7 px-2 text-[11.5px] text-[#52525B]"
              >
                <PanelRightOpen className="h-3.5 w-3.5" />
                <span>Sources</span>
              </Button>
            )}
          </div>
        </div>
      </header>

      {/* Scrollable Serene Paper Canvas */}
      <div
        ref={scrollContainerRef}
        className="flex-1 min-w-0 overflow-y-auto px-8 pt-10 pb-40"
      >
        <div className="mx-auto w-full min-w-0 max-w-[700px] space-y-10">
          {turns.length === 0 ? (
            <div className="pt-8 space-y-6">
              <div className="space-y-2.5">
                <PramanaLogo size={28} className="mb-3" />
                <div className="font-ui flex flex-wrap items-center gap-2 text-[12px] text-[#78716C]">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#166534]" />
                    <span className="font-mono tabular-nums text-[#52525B]">
                      {totalDocCount}
                    </span>{" "}
                    indexed sources
                  </span>
                  <span>·</span>
                  <span>Hybrid RRF + Cross-Encoder</span>
                  <span>·</span>
                  <span>EN · हिं · বা Voice</span>
                </div>
                <EditorialTextReveal
                  as="h2"
                  text="Ask across your enterprise knowledge base."
                  className="font-editorial text-[32px] font-medium tracking-[-0.025em] leading-[1.18] text-[#18181B]"
                />
                <p className="max-w-lg text-[14.5px] leading-[1.6] text-[#52525B]">
                  Search 300+ page policies, financial reports, Hindi, and Bengali
                  documents with inline page citations and full PDF preview.
                </p>
              </div>

              <div className="space-y-3">
                <VantaTabs
                  variant="segmented"
                  value={starterTopic}
                  onValueChange={(val) => setStarterTopic(val as StarterTopic)}
                >
                  <VantaTabsList className="font-ui">
                    {STARTER_TOPICS.map((topic) => (
                      <VantaTabsTab
                        key={topic.value}
                        value={topic.value}
                        activeTone="paper"
                        className="px-2.5 py-1 text-[11.5px]"
                      >
                        {topic.label}
                      </VantaTabsTab>
                    ))}
                  </VantaTabsList>
                </VantaTabs>

                <motion.div
                  key={starterTopic}
                  initial={{ opacity: 0, y: 6 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.18, ease: EASE_OUT }}
                  className="grid grid-cols-1 gap-2.5 sm:grid-cols-2"
                >
                  {visibleStarters.map((item) => (
                    <motion.button
                      key={item.query}
                      type="button"
                      whileTap={{ scale: 0.99 }}
                      onClick={() => {
                        onChangeLang(item.lang);
                        onSendQuery(item.query);
                      }}
                      className="group flex flex-col items-start gap-1.5 rounded-xl border border-[#E6E4DF] bg-[#FAF9F7] px-3.5 py-3 text-left transition-colors duration-150 hover:border-[#D6D3CC] hover:bg-white cursor-pointer"
                    >
                      <div className="flex w-full items-center justify-between gap-2">
                        <span className="text-[11px] font-medium text-[#78716C] group-hover:text-[#1D4ED8] transition-colors">
                          {item.category}
                        </span>
                        <ArrowUpRight className="h-3.5 w-3.5 text-[#A8A29E] transition-transform duration-150 group-hover:translate-x-0.5 group-hover:-translate-y-0.5 group-hover:text-[#1D4ED8]" />
                      </div>
                      <span className="line-clamp-2 text-[13px] leading-[1.45] text-[#18181B]">
                        {item.query}
                      </span>
                    </motion.button>
                  ))}
                </motion.div>
              </div>

              <div className="flex items-center justify-between pt-1">
                <span className="font-ui text-[11.5px] text-[#78716C]">
                  Press <kbd className="rounded border border-[#E6E4DF] bg-[#FAF9F7] px-1.5 py-0.5 font-mono text-[10.5px] text-[#52525B]">/</kbd> to focus composer
                </span>
                <ExpandBadge
                  onClick={() => {
                    onChangeLang("en");
                    onSendQuery(STARTER_PROMPTS[1].query);
                  }}
                >
                  Compare NIST SC-7(4) & SC-7(5)
                </ExpandBadge>
              </div>
            </div>
          ) : (
            turns.map((turn, turnIdx) => {
              const isSelected = inspectedTurn?.id === turn.id;
              return (
                <article
                  key={turn.id}
                  onClick={() => onSelectTurn(turn.id)}
                  className={cn(
                    "min-w-0 w-full space-y-2 transition-opacity",
                    turnIdx > 0 && "border-t border-[#E6E4DF] pt-9",
                  )}
                >
                  {/* Editorial Newsreader Question Headline */}
                  <EditorialTextReveal
                    as="h2"
                    text={turn.query}
                    className="font-editorial text-[26px] font-medium tracking-[-0.025em] leading-[1.26] text-[#18181B]"
                  />

                  {turn.telemetry?.rewritten_query && (
                    <p className="font-ui text-[12px] text-[#78716C]">
                      Context search: <span className="text-[#52525B]">{turn.telemetry.rewritten_query}</span>
                    </p>
                  )}

                  {/* Single-Line Collapsible Execution Trace Drawer */}
                  <ExecutionStepper
                    stageState={turn.stageState}
                    telemetry={turn.telemetry}
                    sourceCount={turn.citations.length}
                    isStreaming={turn.isStreaming}
                    isPlayingAudio={isPlayingAudio && latestTurn?.id === turn.id}
                  />

                  {turn.error && (
                    <div className="flex items-center gap-2 rounded-xl border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#991B1B]">
                      <AlertCircle className="h-4 w-4 shrink-0" />
                      <span>{turn.error}</span>
                    </div>
                  )}

                  {/* Direct Streamed OpenUI 1.0 Output directly on #FFFFFF paper */}
                  {turn.openuiText ? (
                    <div
                      className="pramana-openui-canvas min-w-0 w-full overflow-visible pt-1"
                      onClickCapture={(e) => {
                        const anchor = (e.target as HTMLElement | null)?.closest(
                          "a",
                        );
                        const cite = parsePramanaCiteHref(
                          anchor?.getAttribute("href"),
                        );
                        if (cite) {
                          e.preventDefault();
                          e.stopPropagation();
                          onCitationClick(turn.id, cite.docName, cite.pageNumber);
                        }
                      }}
                    >
                      <CitationProvider
                        citations={turn.citations}
                        activeChunkId={isSelected ? activeChunkId : null}
                        onCitationClick={(docName, pageNumber) =>
                          onCitationClick(turn.id, docName, pageNumber)
                        }
                      >
                        <OpenUIRenderBoundary fallbackText={turn.openuiText}>
                          <Renderer
                            response={adaptLegacyOpenUIIfNeeded(turn.openuiText)}
                            library={pramanaLibrary}
                            isStreaming={turn.isStreaming}
                            onAction={(event) => {
                              if (event.type === "OpenSource") {
                                const docName = String(
                                  event.params?.docName ?? "",
                                ).trim();
                                const pageNum = Number(
                                  event.params?.page ?? 1,
                                );
                                if (docName) {
                                  onCitationClick(
                                    turn.id,
                                    docName,
                                    Number.isFinite(pageNum) && pageNum > 0
                                      ? pageNum
                                      : 1,
                                  );
                                }
                                return;
                              }
                              if (event.type === "continue_conversation") {
                                const msg = String(
                                  event.humanFriendlyMessage ||
                                    event.params?.message ||
                                    "",
                                ).trim();
                                if (msg) {
                                  onSendQuery(msg);
                                }
                              }
                            }}
                          />
                        </OpenUIRenderBoundary>
                      </CitationProvider>
                    </div>
                  ) : turn.isStreaming ? (
                    <div className="space-y-2.5 pt-2 animate-pulse">
                      <div className="h-4 w-52 rounded-md bg-[#F7F6F3]" />
                      <div className="h-3.5 w-full rounded-md bg-[#FAF9F7]" />
                      <div className="h-3.5 w-11/12 rounded-md bg-[#FAF9F7]" />
                      <div className="h-3.5 w-3/4 rounded-md bg-[#F7F6F3]" />
                    </div>
                  ) : null}

                  {!turn.isStreaming && turn.openuiText && (
                    <motion.div
                      initial={{ opacity: 0, y: 4 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.18, ease: EASE_OUT }}
                      onClick={(e) => e.stopPropagation()}
                      className="font-ui flex flex-wrap items-center justify-between gap-2 pt-2.5"
                    >
                      <div className="flex flex-wrap items-center gap-0.5 text-[11.5px] text-[#78716C]">
                        {!turn.telemetry?.abstained && (
                          <>
                            <button
                              type="button"
                              onClick={() =>
                                onSendQuery(
                                  turn.telemetry?.detected_lang === "hi"
                                    ? "आसान शब्दों में समझाओ"
                                    : turn.telemetry?.detected_lang === "bn"
                                      ? "সহজ ভাষায় বোঝাও"
                                      : "I don't understand it, explain it",
                                )
                              }
                              className="inline-flex items-center gap-1 rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                            >
                              <Sparkles className="h-3 w-3" />
                              <span>Explain simpler</span>
                            </button>

                            <button
                              type="button"
                              onClick={() => onSendQuery("Give me a concrete example")}
                              className="inline-flex items-center gap-1 rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                            >
                              <Lightbulb className="h-3 w-3" />
                              <span>Example</span>
                            </button>

                            {turn.telemetry?.detected_lang !== "hi" && (
                              <button
                                type="button"
                                onClick={() => onSendQuery("Explain that in Hindi")}
                                className="rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                              >
                                हिन्दी
                              </button>
                            )}

                            {turn.telemetry?.detected_lang !== "bn" && (
                              <button
                                type="button"
                                onClick={() => onSendQuery("Explain that in Bengali")}
                                className="rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                              >
                                বাংলা
                              </button>
                            )}

                            {turn.telemetry?.detected_lang !== "en" && (
                              <button
                                type="button"
                                onClick={() => onSendQuery("Explain that in English")}
                                className="rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                              >
                                English
                              </button>
                            )}
                          </>
                        )}
                      </div>

                      <div className="flex items-center gap-0.5 text-[11.5px] text-[#78716C]">
                        <button
                          type="button"
                          onClick={() =>
                            isPlayingAudio && latestTurn?.id === turn.id
                              ? onBargeIn()
                              : onSpeakTurn(turn)
                          }
                          title={
                            isPlayingAudio && latestTurn?.id === turn.id
                              ? "Stop speech"
                              : "Listen to spoken summary"
                          }
                          className="inline-flex items-center gap-1 rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                        >
                          <Volume2 className="h-3 w-3" />
                          <span>
                            {isPlayingAudio && latestTurn?.id === turn.id
                              ? "Stop"
                              : "Listen"}
                          </span>
                        </button>

                        <button
                          type="button"
                          onClick={() => handleCopyTurn(turn)}
                          title="Copy answer text"
                          className="inline-flex items-center gap-1 rounded-md px-2 py-1 hover:bg-[#F7F6F3] hover:text-[#18181B] transition-colors cursor-pointer"
                        >
                          {copiedTurnId === turn.id ? (
                            <>
                              <Check className="h-3 w-3 text-[#166534]" />
                              <span className="text-[#166534]">Copied</span>
                            </>
                          ) : (
                            <>
                              <Copy className="h-3 w-3" />
                              <span>Copy</span>
                            </>
                          )}
                        </button>

                        {turn.citations.length > 0 && (
                          <button
                            type="button"
                            onClick={() => onOpenSourcesForTurn(turn.id)}
                            className="inline-flex items-center gap-1 rounded-md px-2 py-1 hover:bg-[#EFF6FF] hover:text-[#1D4ED8] transition-colors cursor-pointer"
                          >
                            <BookOpen className="h-3 w-3" />
                            <span>
                              {turn.citations.length}{" "}
                              {turn.citations.length === 1 ? "source" : "sources"}
                            </span>
                          </button>
                        )}
                      </div>
                    </motion.div>
                  )}

                  {turn.strippedCitations.length > 0 && (
                    <div className="flex items-center gap-2 pt-2 text-[12px] text-[#92400E]">
                      <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
                      <span>
                        Withheld {turn.strippedCitations.length} unverified{" "}
                        {turn.strippedCitations.length === 1
                          ? "reference"
                          : "references"}{" "}
                        (
                        {turn.strippedCitations
                          .map((ref) => formatDocTitle(ref))
                          .join(", ")}
                        )
                      </span>
                    </div>
                  )}
                </article>
              );
            })
          )}
        </div>
      </div>

      {/* Floating Paper Composer Dock */}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-white via-white/95 to-transparent px-8 pb-5 pt-8">
        <div className="pointer-events-auto mx-auto max-w-[700px]">
          <AnimatePresence>
            {scopedDocuments.length > 0 && (
              <motion.div
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: 4 }}
                transition={{ duration: 0.16, ease: EASE_OUT }}
                className="font-ui mb-2 flex flex-wrap items-center gap-1.5"
              >
                <span className="text-[11px] text-[#78716C]">Searching in:</span>
                {scopedDocuments.map((doc) => (
                  <button
                    key={doc.id}
                    type="button"
                    onClick={() => onToggleDocFilter(doc.id)}
                    title={`Remove scope filter for ${doc.filename}`}
                    className="inline-flex items-center gap-1 rounded-full border border-[#DBEAFE] bg-[#EFF6FF] px-2.5 py-0.5 text-[11px] font-medium text-[#1D4ED8] hover:bg-[#DBEAFE] transition-colors cursor-pointer"
                  >
                    <span className="max-w-[180px] truncate">
                      {formatDocTitle(doc.filename)}
                    </span>
                    <X className="h-2.5 w-2.5 shrink-0" />
                  </button>
                ))}
                {scopedDocuments.length > 1 && (
                  <button
                    type="button"
                    onClick={onClearDocFilter}
                    className="text-[11px] text-[#78716C] hover:text-[#18181B] px-1 cursor-pointer"
                  >
                    Clear all
                  </button>
                )}
              </motion.div>
            )}
          </AnimatePresence>

          {(isRecording || isPlayingAudio || micError) && (
            <div className="mb-2.5 flex items-center justify-between gap-3 rounded-xl border border-[#E6E4DF] bg-[#FAF9F7] px-3.5 py-2">
              {isRecording ? (
                <div className="flex flex-1 items-center gap-3">
                  <span className="h-2 w-2 rounded-full bg-[#1D4ED8] animate-pulse" />
                  <span className="text-[12px] font-medium text-[#18181B]">
                    Listening...
                  </span>
                  <div className="flex h-4 flex-1 items-center gap-0.5 max-w-[180px]">
                    {waveformBars.map((bar, idx) => (
                      <span
                        key={idx}
                        style={{
                          transform: `scaleY(${Math.max(0.18, bar)})`,
                          transformOrigin: "center bottom",
                        }}
                        className="h-4 w-1 rounded-full bg-[#1D4ED8]/80 transition-transform duration-75"
                      />
                    ))}
                  </div>
                </div>
              ) : isPlayingAudio ? (
                <div className="flex flex-1 items-center gap-2 min-w-0">
                  <Volume2 className="h-3.5 w-3.5 shrink-0 text-[#1D4ED8]" />
                  <span className="truncate text-[12px] text-[#52525B]">
                    {activeClauseText || "Speaking verified response..."}
                  </span>
                </div>
              ) : (
                <span className="text-[12px] text-[#991B1B]">{micError}</span>
              )}

              {isRecording && (
                <Button
                  size="sm"
                  variant="default"
                  onClick={onStopAndSendRecording}
                >
                  Send Voice
                </Button>
              )}
            </div>
          )}

          <form
            onSubmit={handleSubmit}
            className="composer-dock-shadow rounded-2xl border border-[#E6E4DF] bg-white px-3.5 py-3 transition-colors focus-within:border-[#1D4ED8] focus-within:ring-2 focus-within:ring-[#EFF6FF]"
          >
            <div className="relative">
              <textarea
                ref={textareaRef}
                rows={2}
                value={inputValue}
                onChange={(e) => setInputValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    handleSubmit();
                  }
                }}
                placeholder="Ask Pramana in English, हिन्दी, or বাংলা..."
                className="w-full resize-none bg-transparent pr-7 text-[14.5px] leading-relaxed text-[#18181B] placeholder:text-[#78716C] focus:outline-none"
              />
              {!inputValue && (
                <kbd
                  aria-hidden="true"
                  className="pointer-events-none absolute right-0.5 top-0.5 hidden sm:inline-block rounded border border-[#E6E4DF] bg-[#FAF9F7] px-1.5 py-0.5 font-mono text-[10px] text-[#78716C]"
                >
                  /
                </kbd>
              )}
            </div>

            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 pt-1.5">
              {/* Calm Left Controls: Language & Voice */}
              <div className="font-ui flex flex-wrap items-center gap-2">
                <VantaTabs
                  variant="segmented"
                  value={lang}
                  onValueChange={(val) => onChangeLang(val as SupportedLang)}
                >
                  <VantaTabsList>
                    {LANG_OPTIONS.map((opt) => (
                      <VantaTabsTab
                        key={opt.value}
                        value={opt.value}
                        className="px-2 py-0.5 text-[11.5px]"
                      >
                        {opt.label}
                      </VantaTabsTab>
                    ))}
                  </VantaTabsList>
                </VantaTabs>

                <button
                  type="button"
                  onClick={onToggleVoiceEnabled}
                  title={
                    voiceEnabled
                      ? "Disable spoken TTS playback"
                      : "Enable spoken TTS playback"
                  }
                  className={cn(
                    "inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11.5px] font-medium transition-colors cursor-pointer",
                    voiceEnabled
                      ? "bg-[#EFF6FF] text-[#1D4ED8]"
                      : "text-[#78716C] hover:bg-[#F7F6F3] hover:text-[#18181B]",
                  )}
                >
                  {voiceEnabled ? (
                    <Volume2 className="h-3.5 w-3.5" />
                  ) : (
                    <VolumeX className="h-3.5 w-3.5" />
                  )}
                  <span className="hidden sm:inline">Voice</span>
                </button>
              </div>

              {/* Right Controls: Barge-In, Mic, Submit */}
              <div className="flex items-center gap-1.5">
                {showBargeInStop && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={onBargeIn}
                    title="Stop active generation or voice"
                  >
                    <Square className="h-3 w-3 fill-current text-[#991B1B]" />
                    Stop
                  </Button>
                )}

                <Button
                  type="button"
                  size="icon"
                  variant={isRecording ? "default" : "secondary"}
                  onClick={
                    isRecording ? onStopAndSendRecording : onStartRecording
                  }
                  title={
                    isRecording
                      ? "Stop recording & send voice query"
                      : "Record voice query"
                  }
                >
                  {isRecording ? (
                    <MicOff className="h-4 w-4" />
                  ) : (
                    <Mic className="h-4 w-4" />
                  )}
                </Button>

                <Button
                  type="submit"
                  size="icon"
                  variant="default"
                  disabled={!inputValue.trim()}
                  title="Send query"
                >
                  <ArrowUp className="h-4 w-4" />
                </Button>
              </div>
            </div>
          </form>
        </div>
      </div>
    </main>
  );
}
