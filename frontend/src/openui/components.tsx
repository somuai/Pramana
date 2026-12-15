import * as React from "react";
import NumberFlow from "@number-flow/react";
import { motion } from "motion/react";
import { AlertTriangle, Check } from "lucide-react";
import type { ComponentRenderProps } from "@openuidev/react-lang";
import { formatCitationRef, formatDocTitle } from "@/lib/formatDocTitle";
import { cn } from "@/lib/utils";
import { useCitationContext } from "@/openui/citationContext";
import type { CitationChunk } from "@/types/pramana";

const CITATION_REGEX = /\[([^,\]]+),\s*p\.\s*(\d+)\]/gi;

interface ParsedNumericValue {
  prefix: string;
  value: number;
  suffix: string;
  decimals: number;
}

/**
 * Parse a metric value string (e.g. "$350", "99.99%", "15 minutes", "2-hour")
 * into NumberFlow-compatible parts when purely Latin/ASCII numeric.
 */
function parseLatinMetricValue(raw: string): ParsedNumericValue | null {
  const clean = raw.trim();
  // Match optional currency/sign prefix, ASCII digits (with commas/decimals), and unit suffix
  const m = clean.match(/^([^\d\u0900-\u09FF-]*?)(-?\d[\d,]*(?:\.\d+)?)(.*)$/);
  if (!m) return null;
  // Reject multi-number ranges like "5% -> 25%" so we render the full string cleanly
  if (/\d/.test(m[3])) return null;

  const numStr = m[2].replace(/,/g, "");
  const num = Number(numStr);
  if (!Number.isFinite(num)) return null;

  const dotIdx = numStr.indexOf(".");
  const decimals = dotIdx === -1 ? 0 : numStr.length - dotIdx - 1;
  return {
    prefix: m[1],
    value: num,
    suffix: m[3],
    decimals,
  };
}

function buildCitationSlotMap(citations: CitationChunk[]): Map<string, number> {
  const map = new Map<string, number>();
  citations.forEach((c, idx) => {
    const key = `${c.doc_name}::${c.page_number}`;
    if (!map.has(key)) {
      map.set(key, idx + 1);
    }
  });
  return map;
}

function CitationPill({
  docName,
  pageNumber,
  slotNumber,
}: {
  docName: string;
  pageNumber: number;
  slotNumber?: number;
}) {
  const { citations, activeChunkId, onCitationClick } = useCitationContext();
  const matched = citations.find(
    (c) => c.doc_name === docName && c.page_number === pageNumber,
  );
  const isActive = matched ? matched.chunk_id === activeChunkId : false;
  const label = slotNumber ? `[${slotNumber}]` : `[p. ${pageNumber}]`;
  const humanTitle = `${formatDocTitle(docName)} · Page ${pageNumber}`;

  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onCitationClick(docName, pageNumber);
      }}
      title={humanTitle}
      aria-label={`Inspect source ${humanTitle}`}
      className={cn(
        "mx-0.5 inline-flex items-center rounded px-1.5 py-0.2 align-baseline text-[11px] font-medium transition-colors cursor-pointer",
        isActive
          ? "bg-[#1D4ED8] text-white"
          : "bg-[#EFF6FF] text-[#1D4ED8] hover:bg-[#DBEAFE]",
      )}
    >
      {label}
    </button>
  );
}

function renderInlineTextWithCitations(
  text: string,
  slotMap: Map<string, number>,
): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  let lastIdx = 0;
  let match: RegExpExecArray | null;
  CITATION_REGEX.lastIndex = 0;

  while ((match = CITATION_REGEX.exec(text)) !== null) {
    if (match.index > lastIdx) {
      parts.push(
        <React.Fragment key={`t-${lastIdx}`}>
          {renderInlineFormatting(text.slice(lastIdx, match.index))}
        </React.Fragment>,
      );
    }
    const docName = match[1].trim();
    const pageNumber = Number(match[2]);
    const slot = slotMap.get(`${docName}::${pageNumber}`);
    parts.push(
      <CitationPill
        key={`c-${match.index}-${docName}-${pageNumber}`}
        docName={docName}
        pageNumber={pageNumber}
        slotNumber={slot}
      />,
    );
    lastIdx = match.index + match[0].length;
  }

  if (lastIdx < text.length) {
    parts.push(
      <React.Fragment key={`t-end-${lastIdx}`}>
        {renderInlineFormatting(text.slice(lastIdx))}
      </React.Fragment>,
    );
  }
  return parts;
}

function renderInlineFormatting(segment: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const tokenRe = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0;
  let m: RegExpExecArray | null;

  while ((m = tokenRe.exec(segment)) !== null) {
    if (m.index > last) {
      nodes.push(segment.slice(last, m.index));
    }
    const token = m[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong key={`b-${m.index}`} className="font-medium text-[#18181B]">
          {token.slice(2, -2)}
        </strong>,
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={`code-${m.index}`}
          className="rounded border border-[#E6E4DF] bg-[#FAF9F7] px-1 py-0.5 text-[13px] text-[#18181B]"
        >
          {token.slice(1, -1)}
        </code>,
      );
    }
    last = m.index + token.length;
  }
  if (last < segment.length) {
    nodes.push(segment.slice(last));
  }
  return nodes;
}

function EditorialProse({
  markdown,
  slotMap,
}: {
  markdown: string;
  slotMap: Map<string, number>;
}) {
  const lines = markdown.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let listBuffer: string[] = [];

  const flushList = (keyPrefix: string) => {
    if (listBuffer.length === 0) return;
    blocks.push(
      <ul key={keyPrefix} className="my-3 space-y-2 pl-5 list-disc marker:text-[#78716C]">
        {listBuffer.map((item, idx) => (
          <li key={`${keyPrefix}-${idx}`} className="leading-[1.68] text-[#18181B]">
            {renderInlineTextWithCitations(item, slotMap)}
          </li>
        ))}
      </ul>,
    );
    listBuffer = [];
  };

  lines.forEach((rawLine, idx) => {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      flushList(`list-${idx}`);
      return;
    }
    if (/^[-*•]\s+/.test(trimmed) || /^\d+\.\s+/.test(trimmed)) {
      listBuffer.push(trimmed.replace(/^([-*•]|\d+\.)\s+/, ""));
      return;
    }
    flushList(`list-pre-${idx}`);

    if (trimmed.startsWith("### ")) {
      blocks.push(
        <h4
          key={`h4-${idx}`}
          className="mt-5 mb-1.5 text-[15px] font-medium text-[#18181B]"
        >
          {renderInlineTextWithCitations(trimmed.slice(4), slotMap)}
        </h4>,
      );
      return;
    }
    if (trimmed.startsWith("## ") || trimmed.startsWith("# ")) {
      blocks.push(
        <h3
          key={`h3-${idx}`}
          className="mt-5 mb-2 text-[17px] font-medium tracking-tight text-[#18181B]"
        >
          {renderInlineTextWithCitations(trimmed.replace(/^#+\s+/, ""), slotMap)}
        </h3>,
      );
      return;
    }

    blocks.push(
      <p key={`p-${idx}`} className="my-2.5 text-[15.5px] leading-[1.68] text-[#18181B]">
        {renderInlineTextWithCitations(trimmed, slotMap)}
      </p>,
    );
  });

  flushList("list-end");
  return <div className="space-y-1">{blocks}</div>;
}

const BLOCK_TRANSITION = {
  duration: 0.22,
  ease: [0.22, 1, 0.36, 1] as const,
};

export interface AnswerProseProps {
  title?: string | null;
  proseMarkdown?: string | null;
  blocks?: unknown[] | null;
}

export function AnswerProseComponent({
  props,
  renderNode,
  bindSource,
}: ComponentRenderProps<AnswerProseProps>) {
  const { citations } = useCitationContext();
  const slotMap = React.useMemo(() => buildCitationSlotMap(citations), [citations]);
  const title = typeof props.title === "string" ? props.title.trim() : "";
  const prose =
    typeof props.proseMarkdown === "string" ? props.proseMarkdown.trim() : "";
  const blocks = Array.isArray(props.blocks) ? props.blocks : [];

  return (
    <div {...bindSource?.()} className="space-y-5">
      {/* Direct reading prose directly on #FFFFFF canvas — zero box-inside-box */}
      {(title || prose) && (
        <div>
          {title && (
            <h3
              {...bindSource?.("title")}
              className="mb-2 text-[17px] font-medium tracking-tight text-[#18181B]"
            >
              {title}
            </h3>
          )}
          {prose && (
            <div {...bindSource?.("proseMarkdown")}>
              <EditorialProse markdown={prose} slotMap={slotMap} />
            </div>
          )}
        </div>
      )}

      {blocks.length > 0 && (
        <div className="space-y-4">
          {blocks.map((block, idx) => (
            <div key={`blk-${idx}`}>{renderNode(block)}</div>
          ))}
        </div>
      )}
    </div>
  );
}

export interface ComparisonTableProps {
  title: string;
  columns: string[];
  rows: string[][];
}

export function ComparisonTableComponent({
  props,
  bindSource,
}: ComponentRenderProps<ComparisonTableProps>) {
  const { citations } = useCitationContext();
  const slotMap = React.useMemo(() => buildCitationSlotMap(citations), [citations]);
  const columns = Array.isArray(props.columns) ? props.columns : [];
  const rows = Array.isArray(props.rows) ? props.rows : [];

  return (
    <motion.div
      {...bindSource?.()}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={BLOCK_TRANSITION}
      className="min-w-0 w-full max-w-full overflow-hidden rounded-xl border border-[#E6E4DF] bg-white"
    >
      {props.title && (
        <div className="font-ui border-b border-[rgba(24,24,27,0.08)] bg-[#FAF9F7] px-4 py-2.5">
          <span className="font-ui-510 text-[13px] text-[#18181B]">
            {props.title}
          </span>
        </div>
      )}
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-left text-[13.5px]">
          <thead>
            <tr className="font-ui border-b border-[rgba(24,24,27,0.08)] bg-[#FAF9F7]/60">
              {columns.map((col, idx) => (
                <th
                  key={`col-${idx}`}
                  className="font-ui-510 px-4 py-2.5 text-[12px] text-[#52525B]"
                >
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-[#E6E4DF]">
            {rows.map((row, rIdx) => (
              <tr
                key={`row-${rIdx}`}
                className="transition-colors hover:bg-[#FAF9F7]"
              >
                {(Array.isArray(row) ? row : []).map((cell, cIdx) => {
                  const rawCell = String(cell);
                  const trimmedCell = rawCell.trim();
                  const cleanDocTitle =
                    cIdx === 0 && /\.(pdf|txt)$/i.test(trimmedCell)
                      ? formatDocTitle(rawCell)
                      : rawCell;
                  const keepNoWrap = cIdx === 0 && trimmedCell.length <= 24;
                  return (
                    <td
                      key={`cell-${rIdx}-${cIdx}`}
                      className={cn(
                        "px-4 py-2.5 align-top text-[#18181B]",
                        keepNoWrap && "whitespace-nowrap font-medium",
                      )}
                    >
                      {renderInlineTextWithCitations(cleanDocTitle, slotMap)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </motion.div>
  );
}

export interface MetricItem {
  label: string;
  value: string;
  unit?: string | null;
  status?: "ok" | "warn" | "info" | null;
}

export interface MetricGridProps {
  metrics: MetricItem[];
}

export function MetricGridComponent({
  props,
  bindSource,
}: ComponentRenderProps<MetricGridProps>) {
  const { citations } = useCitationContext();
  const slotMap = React.useMemo(() => buildCitationSlotMap(citations), [citations]);
  const metrics = Array.isArray(props.metrics) ? props.metrics : [];

  return (
    <motion.div
      {...bindSource?.()}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={BLOCK_TRANSITION}
      className="grid grid-cols-1 gap-3 sm:grid-cols-2"
    >
      {metrics.map((metric, idx) => {
        const parsed = parseLatinMetricValue(String(metric.value ?? ""));
        const statusDot =
          metric.status === "warn"
            ? "bg-[#92400E]"
            : metric.status === "ok"
              ? "bg-[#166534]"
              : "bg-[#1D4ED8]";

        return (
          <motion.div
            key={`metric-${idx}-${metric.label}`}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ ...BLOCK_TRANSITION, delay: idx * 0.04 }}
            className="flex flex-col justify-between rounded-xl border border-[#E6E4DF] bg-[#FAF9F7] px-4 py-3.5"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-[12px] font-medium text-[#52525B]">
                {metric.label}
              </span>
              <span className={cn("h-1.5 w-1.5 shrink-0 rounded-full", statusDot)} />
            </div>

            <div className="mt-2 text-[22px] font-medium tracking-tight text-[#18181B] tabular-nums">
              {parsed ? (
                <span className="inline-flex items-baseline">
                  {parsed.prefix && <span>{parsed.prefix}</span>}
                  <NumberFlow
                    value={parsed.value}
                    format={{
                      minimumFractionDigits: parsed.decimals,
                      maximumFractionDigits: parsed.decimals,
                    }}
                  />
                  {parsed.suffix && (
                    <span className="ml-0.5 text-[15px] font-normal text-[#52525B]">
                      {parsed.suffix}
                    </span>
                  )}
                </span>
              ) : (
                metric.value
              )}
            </div>

            {metric.unit && (
              <div className="mt-2 truncate text-[11.5px] text-[#78716C]">
                {renderInlineTextWithCitations(
                  formatCitationRef(metric.unit, slotMap),
                  slotMap,
                )}
              </div>
            )}
          </motion.div>
        );
      })}
    </motion.div>
  );
}

export interface ChecklistItem {
  step: string;
  owner?: string | null;
  citation?: string | null;
}

export interface PolicyChecklistProps {
  title: string;
  items: ChecklistItem[];
}

export function PolicyChecklistComponent({
  props,
  bindSource,
}: ComponentRenderProps<PolicyChecklistProps>) {
  const { citations } = useCitationContext();
  const slotMap = React.useMemo(() => buildCitationSlotMap(citations), [citations]);
  const items = Array.isArray(props.items) ? props.items : [];

  return (
    <motion.div
      {...bindSource?.()}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={BLOCK_TRANSITION}
      className="rounded-xl border border-[#E6E4DF] bg-[#FAF9F7] p-4"
    >
      {props.title && (
        <div className="mb-3 flex items-center gap-2 border-b border-[#E6E4DF] pb-2.5">
          <span className="flex h-5 w-5 items-center justify-center rounded-full bg-[#F0FDF4] text-[#166534]">
            <Check className="h-3 w-3" />
          </span>
          <span className="text-[13px] font-medium text-[#18181B]">
            {props.title}
          </span>
        </div>
      )}

      <ol className="space-y-3">
        {items.map((item, idx) => (
          <motion.li
            key={`chk-${idx}`}
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ ...BLOCK_TRANSITION, delay: idx * 0.035 }}
            className="flex items-start gap-3 text-[14px]"
          >
            <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border border-[#E6E4DF] bg-white text-[11px] font-medium text-[#52525B] tabular-nums">
              {idx + 1}
            </span>
            <div className="min-w-0 flex-1 leading-[1.6] text-[#18181B]">
              <span>{renderInlineTextWithCitations(item.step, slotMap)}</span>
              {(item.owner || item.citation) && (
                <div className="mt-1 flex flex-wrap items-center gap-2 text-[12px] text-[#78716C]">
                  {item.owner && <span>Owner: {item.owner}</span>}
                  {item.citation && (
                    <span>
                      {renderInlineTextWithCitations(
                        formatCitationRef(item.citation, slotMap),
                        slotMap,
                      )}
                    </span>
                  )}
                </div>
              )}
            </div>
          </motion.li>
        ))}
      </ol>
    </motion.div>
  );
}

export interface AbstentionCalloutProps {
  title: string;
  reason: string;
  closestDocs: string[];
}

export function AbstentionCalloutComponent({
  props,
  bindSource,
}: ComponentRenderProps<AbstentionCalloutProps>) {
  const closest = Array.isArray(props.closestDocs) ? props.closestDocs : [];

  return (
    <motion.div
      {...bindSource?.()}
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={BLOCK_TRANSITION}
      className="rounded-xl border border-[#FDE68A] bg-[#FFFBEB] p-5 text-[#92400E]"
    >
      <div className="flex items-start gap-3">
        <div className="mt-0.5 shrink-0 text-[#92400E]">
          <AlertTriangle className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1 space-y-2">
          <h4 className="text-[14.5px] font-medium text-[#92400E]">
            {props.title || "Insufficient verified evidence"}
          </h4>
          <p className="text-[14px] leading-[1.65] text-[#92400E]/90">
            {props.reason}
          </p>
          {closest.length > 0 && (
            <div className="pt-2">
              <div className="mb-1.5 text-[11.5px] font-medium text-[#92400E]/75">
                Closest inspected documents (below threshold)
              </div>
              <div className="flex flex-wrap gap-1.5">
                {closest.map((doc, idx) => (
                  <span
                    key={`close-${idx}-${doc}`}
                    title={doc}
                    className="rounded-md border border-[#FDE68A] bg-white/75 px-2 py-0.5 text-[12px] text-[#92400E]"
                  >
                    {formatDocTitle(doc)}
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </motion.div>
  );
}
