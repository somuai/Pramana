import * as React from "react";
import { AlertTriangle, Check, Loader2 } from "lucide-react";
import {
  Collapsible,
  CollapsibleIndicator,
  CollapsibleItem,
  CollapsiblePanel,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import type { ExecutionStageState, PipelineTelemetry } from "@/types/pramana";

const TRACE_STEPS = [
  { id: "cache", label: "Cache" },
  { id: "retrieval", label: "Hybrid" },
  { id: "generation", label: "OpenUI" },
  { id: "done", label: "Verified" },
] as const;

export interface ExecutionStepperProps {
  stageState: ExecutionStageState;
  telemetry: PipelineTelemetry | null;
  sourceCount: number;
  isStreaming: boolean;
  isPlayingAudio: boolean;
}

function formatCacheLabel(cacheHit: ExecutionStageState["cacheHit"]): string | null {
  if (cacheHit === "tier1_exact") return "Tier-1 cache";
  if (cacheHit === "tier2_semantic") return "Tier-2 semantic cache";
  return null;
}

function formatModelBadge(telemetry: PipelineTelemetry | null): string | null {
  if (!telemetry) return null;
  if (telemetry.provider === "bedrock") return "Nova 2 Lite";
  if (telemetry.provider === "gemini") return "Gemini 3.5";
  return null;
}

export function ExecutionStepper({
  stageState,
  telemetry,
  sourceCount,
  isStreaming,
  isPlayingAudio,
}: ExecutionStepperProps) {
  const [expanded, setExpanded] = React.useState(false);
  const { currentStage, completedStages, abstained, cacheHit, statusMessage } =
    stageState;

  const isDone = currentStage === "done" && !isStreaming;
  const cacheLabel = formatCacheLabel(cacheHit);
  const modelLabel = formatModelBadge(telemetry);
  const latencyText = telemetry
    ? `${Math.max(1, Math.round(telemetry.total_ms))} ms`
    : null;

  let summaryText = statusMessage || "Inspecting sources...";
  if (isDone) {
    if (abstained) {
      summaryText = `Abstained · insufficient verified evidence${latencyText ? ` · ${latencyText}` : ""}`;
    } else {
      const parts = [
        `Grounded in ${sourceCount} source${sourceCount === 1 ? "" : "s"}`,
      ];
      if (latencyText) parts.push(latencyText);
      if (modelLabel) parts.push(modelLabel);
      if (cacheLabel) parts.push(cacheLabel);
      if (isPlayingAudio) parts.push("Speaking");
      summaryText = parts.join(" · ");
    }
  } else if (isStreaming && isPlayingAudio) {
    summaryText = `${summaryText} · Speaking`;
  }

  return (
    <div className="font-ui mb-3">
      <Collapsible open={expanded} onOpenChange={(nextOpen) => setExpanded(nextOpen)}>
        <CollapsibleTrigger>
          {abstained ? (
            <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[#FFFBEB] text-[#92400E]">
              <AlertTriangle className="h-2.5 w-2.5" />
            </span>
          ) : isDone ? (
            <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[#F0FDF4] text-[#166534]">
              <Check className="h-2.5 w-2.5" />
            </span>
          ) : (
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[#1D4ED8]" />
          )}

          <span className="truncate">{summaryText}</span>

          <CollapsibleIndicator />
        </CollapsibleTrigger>

        <CollapsiblePanel>
          <div className="mt-1.5 flex flex-wrap items-center gap-3 border-l-2 border-[#E6E4DF] pl-3 py-1 text-[12px] text-[#52525B]">
            {TRACE_STEPS.map((step, idx) => {
              const isCompleted =
                completedStages.includes(step.id) ||
                (step.id === "done" && currentStage === "done");
              const isActive = isStreaming && currentStage === step.id;
              const isAbstainNode = abstained && step.id === "done";

              return (
                <CollapsibleItem
                  key={step.id}
                  className="inline-flex items-center gap-3"
                >
                  <span
                    className={cn(
                      "inline-flex items-center gap-1.5",
                      isAbstainNode
                        ? "font-medium text-[#92400E]"
                        : isCompleted
                          ? "font-medium text-[#18181B]"
                          : isActive
                            ? "font-medium text-[#1D4ED8]"
                            : "text-[#78716C]",
                    )}
                  >
                    {isAbstainNode ? (
                      <AlertTriangle className="h-3 w-3 text-[#92400E]" />
                    ) : isCompleted ? (
                      <Check className="h-3 w-3 text-[#166534]" />
                    ) : isActive ? (
                      <Loader2 className="h-3 w-3 animate-spin text-[#1D4ED8]" />
                    ) : (
                      <span className="h-1.5 w-1.5 rounded-full bg-[#D6D3CC]" />
                    )}
                    {isAbstainNode ? "Abstained" : step.label}
                  </span>
                  {idx < TRACE_STEPS.length - 1 && (
                    <span className="text-[#D6D3CC]">→</span>
                  )}
                </CollapsibleItem>
              );
            })}
          </div>
        </CollapsiblePanel>
      </Collapsible>
    </div>
  );
}
