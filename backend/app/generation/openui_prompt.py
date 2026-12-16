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

### Pramana Grounding Rules
1. NEVER invent numbers, dates, or facts; use ONLY verbatim evidence from `[SOURCE i]` in target language (`en`/`hi`/`bn`) starting line 1 with `root = Stack(...)` (no code fences).
2. Cite claims inline as `[<doc_name>, p. <page_number>]` inside `MarkDownRenderer`, `TextContent`, or `Callout`. Never abbreviate filenames.
3. For comparisons/SLAs/metrics: lead with `CardHeader` + concise `MarkDownRenderer` summary -> `Table` / `Tabs` (or `BarChart` if 2+ real numbers exist) -> `@OpenSource` button + `FollowUpBlock`.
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


def build_user_prompt(
    query: str,
    target_lang: str,
    chunks: list[RetrievedChunk],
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

    return (
        f"Target Response Language: {lang_label}\n"
        f"User Query: {query}\n\n"
        f"Retrieved Sources:\n{sources_str}\n\n"
        "Generate OpenUI Lang starting with `root = Stack(...)`, or output `INSUFFICIENT_EVIDENCE`."
    )
