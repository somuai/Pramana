/**
 * Translates stored pre-upgrade `root = AnswerProse(...)` OpenUI strings from
 * historical database sessions into valid OpenUI 1.0 `root = Stack(...)`
 * statements so older Recent Chats render with zero parser errors.
 */
export function adaptLegacyOpenUIIfNeeded(raw: string): string {
  if (!raw || !raw.includes("AnswerProse(")) {
    return raw;
  }

  let out = raw;
  // Standalone abstention form: root = AnswerProse(null, null, [callout])
  out = out.replace(
    /root\s*=\s*AnswerProse\(\s*null\s*,\s*null\s*,\s*\[([^\]]+)\]\s*\)/g,
    "root = Stack([$1])",
  );

  // Full AnswerProse(title, prose, blocks) -> Stack([CardHeader?, MarkDownRenderer?, ...blocks])
  const match = out.match(/root\s*=\s*AnswerProse\(([\s\S]*?)\)(?=\r?\n|$)/);
  if (match) {
    const args = splitTopLevelArgs(match[1]);
    const titleExpr = (args[0] || "null").trim();
    const proseExpr = (args[1] || "null").trim();
    const blocksExpr = (args[2] || "null").trim();

    const stackRefs: string[] = [];
    const defs: string[] = [];

    if (titleExpr && titleExpr !== "null") {
      stackRefs.push("_legacy_hdr");
      defs.push(`_legacy_hdr = CardHeader(${titleExpr}, null)`);
    }
    if (proseExpr && proseExpr !== "null") {
      stackRefs.push("_legacy_body");
      defs.push(`_legacy_body = MarkDownRenderer(${proseExpr})`);
    }
    if (blocksExpr && blocksExpr !== "null") {
      const inner = blocksExpr.replace(/^\[/, "").replace(/\]$/, "").trim();
      if (inner) {
        for (const item of splitTopLevelArgs(inner)) {
          const id = item.trim();
          if (id) stackRefs.push(id);
        }
      }
    }

    if (stackRefs.length > 0) {
      const replacement = [`root = Stack([${stackRefs.join(", ")}])`, ...defs].join("\n");
      out = out.replace(match[0], replacement);
    }
  }

  // Replace legacy child component builders with OpenUI 1.0 equivalents cleanly
  out = out
    .replace(/MetricGrid\s*\(/g, "_legacy_metrics_placeholder(")
    .replace(/ComparisonTable\s*\(/g, "_legacy_table_placeholder(")
    .replace(/PolicyChecklist\s*\(/g, "_legacy_steps_placeholder(");

  // Convert legacy MetricGrid / ComparisonTable / PolicyChecklist assignments safely into Callouts/Markdown
  const convertedLines = out.split(/\r?\n/).map((line) => {
    const m = line.match(
      /^\s*([A-Za-z_]\w*)\s*=\s*(_legacy_metrics_placeholder|_legacy_table_placeholder|_legacy_steps_placeholder)\(([\s\S]+)\)\s*$/,
    );
    if (!m) return line;
    const varName = m[1];
    const kind = m[2];
    const rawArgs = splitTopLevelArgs(m[3]);
    try {
      if (kind === "_legacy_metrics_placeholder") {
        const items = JSON.parse(rawArgs[0] || "[]") as Array<{
          label?: string;
          value?: string;
          unit?: string;
        }>;
        const md = items
          .map((it) => `- **${it.label ?? ""}**: ${it.value ?? ""} ${it.unit ? `(${it.unit})` : ""}`.trim())
          .join("\n");
        return `${varName} = MarkDownRenderer(${JSON.stringify(md || "Metrics")})`;
      }
      if (kind === "_legacy_table_placeholder") {
        const t = JSON.parse(rawArgs[0] || '"Comparison"') as string;
        const cols = JSON.parse(rawArgs[1] || "[]") as string[];
        const rows = JSON.parse(rawArgs[2] || "[]") as string[][];
        const colDefs = cols.map((colName, cIdx) => {
          const colVals = rows.map((r) => String(r[cIdx] ?? ""));
          return `Col(${JSON.stringify(colName)}, ${JSON.stringify(colVals)})`;
        });
        return `${varName} = Table([${colDefs.join(", ")}])\n_legacy_tbl_hdr_${varName} = TextContent(${JSON.stringify(t)}, "small-heavy")`;
      }
      if (kind === "_legacy_steps_placeholder") {
        const t = JSON.parse(rawArgs[0] || '"Checklist"') as string;
        const items = JSON.parse(rawArgs[1] || "[]") as Array<{
          step?: string;
          owner?: string;
          citation?: string;
        }>;
        const md = `**${t}**\n` + items.map((it, idx) => `${idx + 1}. ${it.step ?? ""} ${it.citation ?? ""}`).join("\n");
        return `${varName} = MarkDownRenderer(${JSON.stringify(md)})`;
      }
    } catch {
      return `${varName} = TextContent("Legacy summary item")`;
    }
    return line;
  });

  return convertedLines.join("\n");
}

function splitTopLevelArgs(src: string): string[] {
  const args: string[] = [];
  let cur = "";
  let paren = 0;
  let bracket = 0;
  let brace = 0;
  let inStr = false;
  let esc = false;

  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    cur += ch;
    if (inStr) {
      if (esc) esc = false;
      else if (ch === "\\") esc = true;
      else if (ch === '"') inStr = false;
      continue;
    }
    if (ch === '"') inStr = true;
    else if (ch === "(") paren++;
    else if (ch === ")") paren = Math.max(0, paren - 1);
    else if (ch === "[") bracket++;
    else if (ch === "]") bracket = Math.max(0, bracket - 1);
    else if (ch === "{") brace++;
    else if (ch === "}") brace = Math.max(0, brace - 1);
    else if (ch === "," && paren === 0 && bracket === 0 && brace === 0) {
      args.push(cur.slice(0, -1).trim());
      cur = "";
    }
  }
  if (cur.trim()) args.push(cur.trim());
  return args;
}
