"""Static prompt prefix for single-pass OpenUI 1.0 Lang generation (KV-cache friendly)."""

from __future__ import annotations

import re
from pathlib import Path

from app.retrieval.hybrid import RetrievedChunk

_PROMPT_SPEC_PATH = Path(__file__).with_name("openui_system_prompt.txt")
_RAW_SPEC_PROMPT = _PROMPT_SPEC_PATH.read_text(encoding="utf-8").strip()


def _compact_openui_spec(raw: str) -> str:
    """Keep CLI-generated signatures exact while removing verbose boilerplate for <2.3k-token prefixes."""
    txt = re.sub(r"\(TextContent \| [^\n]+\)\[\]", "Component[]", raw)
    txt = re.sub(
        r"## Action — Button Behavior.*?(?=## (?:Hoisting|Examples))",
        "## Actions\nUse `@OpenSource(\"doc_name\", page)` on `Button` to jump to Sources; `@ToAssistant(\"msg\")` sends follow-ups.\n\n",
        txt,
        flags=re.DOTALL,
    )
    txt = re.sub(
        r"## Hoisting & Streaming \(CRITICAL\).*?(?=## Examples)",
        "## Streaming\nEmit `root = Stack(...)` on line 1; forward-reference variables cleanly.\n\n",
        txt,
        flags=re.DOTALL,
    )
    txt = re.sub(r"## Final Verification.*?\Z", "", txt, flags=re.DOTALL)
    return txt.strip()


_BASE_OPENUI_SPEC_PROMPT = _compact_openui_spec(_RAW_SPEC_PROMPT)

_PRAMANA_GROUNDING_ADDENDUM = """

### Pramana Grounding & Scannable Output Architecture
1. NEVER invent numbers, dates, or facts; use ONLY verbatim evidence from `[SOURCE i]` in target language (`en`/`hi`/`bn`) starting line 1 with `root = Stack(...)` (no code fences).
2. Cite claims inline as `[<doc_name>, p. <page_number>]` inside `MarkDownRenderer`, `TextContent`, or `Callout`. Never abbreviate filenames.
3. **ZERO TEXT WALLS (Inverted Pyramid):** Structure every answer for 3-second enterprise scanning—never emit paragraphs longer than 2 sentences inside `MarkDownRenderer`:
   - **Verdict First:** `CardHeader` + concise 1-sentence `Callout("info", <Bottom Line>, <key takeaway [doc, p. X]>)` or tight 1–2 sentence `MarkDownRenderer`.
   - **Key Specs Row (`SnippetCardBlock`):** Whenever 2+ numbers, limits, TTLs, dates, or statuses exist in `[SOURCE i]`, surface 2–3 compact `SnippetCardItem` tiles (`1–3` word label + short metric value).
   - **Structured Visual Body:** For policies/controls/SOPs use `ListBlock` (`ListItem` per distinct rule) + collapsible `Accordion` (`AccordionItem`s) for clause details/exceptions; for comparisons/tiers/metrics use `Tabs` + `Table` (plus `BarChart`/`LineChart` when 2+ real numeric values exist).
   - **Actions:** End with `@OpenSource` `Button` + 2 grounded `FollowUpBlock` pills.
4. If evidence is insufficient, output `INSUFFICIENT_EVIDENCE` on line 1.
""".rstrip()

# Static prefix kept invariant across requests to maximize prompt/KV cache reuse.
OPENUI_SYSTEM_PROMPT_PREFIX = f"{_BASE_OPENUI_SPEC_PROMPT}\n{_PRAMANA_GROUNDING_ADDENDUM}"

_LANG_LABELS = {
    "en": "English (en)",
    "hi": "Hindi in Devanagari script (hi)",
    "bn": "Bengali in Bengali script (bn)",
}


_MAX_SOURCE_CONTEXT_CHARS = 3600

_CLARIFY_INSTRUCTIONS: dict[str, str] = {
    "simplify": (
        "PEDAGOGICAL MODE — SIMPLIFY: The user asked for an easier explanation. "
        "Explain clearly in plain, everyday wording (step-by-step or simple analogy) strictly grounded in `[SOURCE i]`, "
        "defining technical terms cleanly while keeping exact `[doc_name, p. X]` citations."
    ),
    "example": (
        "PEDAGOGICAL MODE — CONCRETE EXAMPLE: The user asked for an example. "
        "Provide a practical, easy-to-follow scenario strictly illustrating the exact rules in `[SOURCE i]`, "
        "without inventing unstated figures, and keep inline `[doc_name, p. X]` citations."
    ),
    "summarize": (
        "PEDAGOGICAL MODE — BRIEF SUMMARY: The user asked for a concise summary. "
        "Summarize the core rules into 3-5 crisp takeaways strictly from `[SOURCE i]` with `[doc_name, p. X]` citations."
    ),
    "elaborate": (
        "PEDAGOGICAL MODE — DEEPER EXPLANATION: The user asked why or for more detail. "
        "Explain the purpose, operational mechanics, and conditions strictly from `[SOURCE i]` with `[doc_name, p. X]` citations."
    ),
    "translate": (
        "PEDAGOGICAL MODE — TARGET LANGUAGE EXPLANATION: Deliver the full explanation naturally in the Target Response Language above, "
        "keeping policy/control codes (e.g. SC-7(4), RPO) and `[doc_name, p. X]` citations exact."
    ),
}


def build_user_prompt(
    query: str,
    target_lang: str,
    chunks: list[RetrievedChunk],
    clarification_style: str | None = None,
    raw_user_query: str | None = None,
) -> str:
    """Format retrieved chunks and query into the dynamic suffix within a tight ~1.8k token context budget."""
    lang_label = _LANG_LABELS.get(target_lang, "English (en)")
    source_blocks: list[str] = []
    remaining_budget = _MAX_SOURCE_CONTEXT_CHARS

    for idx, chunk in enumerate(chunks, start=1):
        if remaining_budget <= 200:
            break
        header = (
            f"[SOURCE {idx} | Doc: {chunk.doc_name} | Page: {chunk.page_number} | Section: {chunk.section_title}]\n"
        )
        body = chunk.content[: min(len(chunk.content), max(400, remaining_budget - len(header)))]
        block = header + body
        if chunk.sibling_context and idx <= 2 and (len(block) + 360) < remaining_budget:
            block += f"\n\n{chunk.sibling_context[:360]}"
        source_blocks.append(block)
        remaining_budget -= len(block)

    sources_str = "\n\n".join(source_blocks) if source_blocks else "[NO SOURCES RETRIEVED]"

    clarify_block = ""
    if clarification_style and clarification_style in _CLARIFY_INSTRUCTIONS:
        clarify_block = (
            f"Clarification Style: {clarification_style}\n"
            f"User Follow-up Request: {(raw_user_query or '').strip()}\n"
            f"{_CLARIFY_INSTRUCTIONS[clarification_style]}\n"
        )

    return (
        f"Target Response Language: {lang_label}\n"
        f"User Query: {query}\n"
        f"{clarify_block}\n"
        f"Retrieved Sources:\n{sources_str}\n\n"
        "Generate OpenUI Lang starting with `root = Stack(...)`, or output `INSUFFICIENT_EVIDENCE`."
    )
