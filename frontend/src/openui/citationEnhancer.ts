import * as React from "react";
import type { CitationChunk } from "../types/pramana";

const INLINE_CITATION_RE = /\[([^,\[\]\n]+),\s*p\.\s*(\d+)\]/gi;

export const PRAMANA_CITE_HASH_PREFIX = "#pramana-cite/";

export function buildCitationSlotMap(
  citations: CitationChunk[],
): Map<string, number> {
  const map = new Map<string, number>();
  citations.forEach((c, idx) => {
    const key = `${c.doc_name}::${c.page_number}`;
    if (!map.has(key)) {
      map.set(key, idx + 1);
    }
  });
  return map;
}

/**
 * Convert `[doc_name, p. X]` citations into internal markdown links
 * `[slot](#pramana-cite/docName/page)` so built-in OpenUI Markdown/TextContent
 * components render clean interactive citation pills without breaking markdown.
 */
export function transformInlineCitationsToLinks(
  text: string,
  citations: CitationChunk[],
): string {
  if (!text || !text.includes("p.")) return text;
  const slotMap = buildCitationSlotMap(citations);
  return text.replace(INLINE_CITATION_RE, (full, rawDoc, rawPage) => {
    const docName = String(rawDoc).trim();
    const pageNumber = Number(rawPage);
    if (!docName || !Number.isFinite(pageNumber) || pageNumber <= 0) {
      return full;
    }
    const slot = slotMap.get(`${docName}::${pageNumber}`);
    const label = slot ? `${slot}` : `p. ${pageNumber}`;
    const href = `${PRAMANA_CITE_HASH_PREFIX}${encodeURIComponent(docName)}/${pageNumber}`;
    return `[${label}](${href} "${docName} · Page ${pageNumber}")`;
  });
}

export function parsePramanaCiteHref(
  href: string | null | undefined,
): { docName: string; pageNumber: number } | null {
  if (!href) return null;
  const idx = href.indexOf(PRAMANA_CITE_HASH_PREFIX);
  if (idx === -1) return null;
  const tail = href.slice(idx + PRAMANA_CITE_HASH_PREFIX.length);
  const slashIdx = tail.lastIndexOf("/");
  if (slashIdx <= 0) return null;
  const docEncoded = tail.slice(0, slashIdx);
  const pageRaw = tail.slice(slashIdx + 1);
  const pageNumber = Number(pageRaw);
  if (!Number.isFinite(pageNumber) || pageNumber <= 0) return null;
  try {
    return {
      docName: decodeURIComponent(docEncoded),
      pageNumber,
    };
  } catch {
    return {
      docName: docEncoded,
      pageNumber,
    };
  }
}

/**
 * Render `[doc_name, p. X]` citations inside plain-text OpenUI props (like Callout)
 * as interactive cobalt pill buttons instead of leaking raw Markdown links.
 */
export function renderInlineCitationsAsNodes(
  text: string,
  citations: CitationChunk[],
  onCitationClick?: (docName: string, pageNumber: number) => void,
): React.ReactNode {
  if (!text || !text.includes("p.")) return text;
  const slotMap = buildCitationSlotMap(citations);
  const re = new RegExp(INLINE_CITATION_RE.source, "gi");
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;

  while ((match = re.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }
    const docName = String(match[1]).trim();
    const pageNumber = Number(match[2]);
    if (!docName || !Number.isFinite(pageNumber) || pageNumber <= 0) {
      nodes.push(match[0]);
    } else {
      const slot = slotMap.get(`${docName}::${pageNumber}`);
      const label = slot ? `${slot}` : `p. ${pageNumber}`;
      nodes.push(
        React.createElement(
          "button",
          {
            key: `cite-${keyIdx++}`,
            type: "button",
            title: `${docName} · Page ${pageNumber}`,
            className: "pramana-inline-cite-pill",
            onClick: (e: React.MouseEvent) => {
              e.stopPropagation();
              onCitationClick?.(docName, pageNumber);
            },
          },
          label,
        ),
      );
    }
    lastIndex = match.index + match[0].length;
  }

  if (nodes.length === 0) return text;
  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }
  return nodes;
}
