"""Single-pass OpenUI Lang streaming processor, CitationVerifier, and TTS clause splitter."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Awaitable

from app.generation.abstention import build_abstention_openui
from app.retrieval.hybrid import RetrievedChunk

_PAGE_LABEL_PAT = r"(?:pp?\.|पृष्ठ|पृ\.|পৃষ্ঠা|পৃ\.)"
_CITATION_RE = re.compile(rf"\[([^\[\],\n]+?),\s*{_PAGE_LABEL_PAT}\s*(\d+)\]")
_MD_STRIP_RE = re.compile(r"[`*_~]+")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def _normalize_doc_name(name: str) -> str:
    return unicodedata.normalize("NFC", name).strip().lower()


class CitationVerifier:
    """Verify inline [doc_name, p. X] citations strictly against retrieved top-5 chunks."""

    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self._valid_exact: set[tuple[str, int]] = set()
        self._stem_to_canonical: dict[tuple[str, int], str] = {}
        self.canonical_by_pair: dict[tuple[str, int], RetrievedChunk] = {}

        for chunk in chunks:
            norm_doc = _normalize_doc_name(chunk.doc_name)
            key = (norm_doc, int(chunk.page_number))
            self._valid_exact.add(key)
            self.canonical_by_pair[key] = chunk

            stem = norm_doc.rsplit(".", 1)[0]
            self._stem_to_canonical[(stem, int(chunk.page_number))] = chunk.doc_name

        self.verified_citations: list[dict[str, object]] = []
        self.stripped_citations: list[str] = []
        self._seen_verified: set[tuple[str, int]] = set()

    def verify_citation(self, doc_name: str, page_number: int) -> str | None:
        """Return canonical '[doc_name, p. X]' if valid in top-5, else None."""
        norm = _normalize_doc_name(doc_name)
        key = (norm, page_number)
        if key in self._valid_exact:
            canonical = self.canonical_by_pair[key].doc_name
        else:
            stem = norm.rsplit(".", 1)[0]
            canonical = self._stem_to_canonical.get((stem, page_number))
            if canonical is None:
                return None

        dedup_key = (_normalize_doc_name(canonical), page_number)
        if dedup_key not in self._seen_verified:
            self._seen_verified.add(dedup_key)
            self.verified_citations.append(
                {"doc_name": canonical, "page_number": page_number}
            )
        return f"[{canonical}, p. {page_number}]"

    def sanitize_text(self, text: str) -> str:
        """Replace valid single or multi-doc brackets with canonical format; strip unverified."""

        def _verify_multi_bracket(match: re.Match[str]) -> str:
            inner = match.group(1)
            # Never confuse OpenUI JSON string array literals (e.g. ["p. 325", "p. 325"]) with citations
            if inner.lstrip().startswith('"'):
                return match.group(0)
            # Only intercept brackets containing English or Indic page references ("p.", "pp.", "पृ.", "पृष्ठ", "পৃ.", "পৃষ্ঠা")
            if not re.search(rf"{_PAGE_LABEL_PAT}\s*\d+", inner, flags=re.IGNORECASE):
                return match.group(0)

            parts = [p.strip() for p in re.split(r"\s*;\s*", inner) if p.strip()]
            verified_out: list[str] = []
            for part in parts:
                # Match "<doc_name>, p. 1", "<doc_name>, pp. 1, 2", "<doc_name>, पृष्ठ 2", etc.
                m = re.match(
                    rf"^(.+?),\s*{_PAGE_LABEL_PAT}\s*(\d+(?:\s*[,&]\s*\d+)*)$",
                    part,
                    flags=re.IGNORECASE,
                )
                if not m:
                    self.stripped_citations.append(f"[{part}]")
                    continue
                raw_doc = m.group(1).strip()
                pages = [int(p) for p in re.findall(r"\d+", m.group(2))]
                for pg in pages:
                    verified = self.verify_citation(raw_doc, pg)
                    if verified is not None:
                        verified_out.append(verified)
                    else:
                        self.stripped_citations.append(f"[{raw_doc}, p. {pg}]")
            return " ".join(verified_out)

        cleaned = re.sub(r"\[([^\[\]\n]+?)\]", _verify_multi_bracket, text)
        # Clean spaces left before punctuation after stripping unverified citations
        cleaned = re.sub(r"\s+([.,।?!;:])", r"\1", cleaned)
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
        return cleaned


def strip_citations_for_tts(text: str, preserve_trailing_space: bool = False) -> str:
    """Strip inline citations and markdown noise before sending text to TTS."""
    no_cite = _CITATION_RE.sub("", text)
    no_md = _MD_STRIP_RE.sub("", no_cite)
    cleaned = re.sub(r"\s+([.,।?!;:])", r"\1", no_md)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    return cleaned.lstrip() if preserve_trailing_space else cleaned.strip()


class _IncrementalOpenUITTSExtractor:
    """Extract spoken clauses incrementally from OpenUI 1.0 prose/callout nodes and AbstentionCallout."""

    def __init__(self) -> None:
        self._line_buf = ""
        self._in_string = False
        self._escaped = False
        self._bracket_depth = 0
        self._brace_depth = 0
        # Stack of [component_name, arg_index, entry_bracket_depth, entry_brace_depth]
        self._call_stack: list[list[Any]] = []
        self._capturing_prose = False
        self._prose_buf = ""

    def _detect_call_name(self) -> str:
        before_paren = self._line_buf[:-1]
        m = re.search(r"([A-Za-z_]\w*)\s*$", before_paren)
        return m.group(1) if m else ""

    def _should_capture_current_arg(self) -> bool:
        if not self._call_stack:
            return False
        comp_name, arg_idx, _, _ = self._call_stack[-1]
        # MarkDownRenderer(textMarkdown=0, variant?=1) & TextContent(text=0, size?=1)
        if comp_name in ("MarkDownRenderer", "TextContent") and arg_idx == 0:
            return True
        # CardHeader(title=0, subtitle?=1)
        if comp_name == "CardHeader" and arg_idx in (0, 1):
            return True
        # Callout / TextCallout(variant=0, title=1, description=2)
        if comp_name in ("Callout", "TextCallout") and arg_idx in (1, 2):
            return True
        # AbstentionCallout(title=0, reason=1, closestDocs=2)
        if comp_name == "AbstentionCallout" and arg_idx == 1:
            return True
        # Legacy AnswerProse(title=0, proseMarkdown=1, blocks=2)
        if comp_name == "AnswerProse" and arg_idx == 1:
            return True
        return False

    def _flush_clauses(self, force_end: bool = False) -> list[str]:
        clauses: list[str] = []
        if not force_end and self._prose_buf.rfind("[") > self._prose_buf.rfind("]"):
            # Wait until an open [doc, p. X] citation bracket closes before splitting on '.'
            return []

        clean = strip_citations_for_tts(
            self._prose_buf, preserve_trailing_space=not force_end
        )
        if not clean.strip():
            if force_end:
                self._prose_buf = ""
            return []

        if force_end:
            clauses.append(clean.strip())
            self._prose_buf = ""
            return clauses

        # Split on sentence-ending punctuation followed by whitespace (preserves 99.9%, $1.50, etc.)
        parts = re.split(r"(?<=[।॥?!])\s+|(?<=\.)\s+|\n+", clean)
        if len(parts) > 1:
            for part in parts[:-1]:
                s = part.strip()
                if s:
                    clauses.append(s)
            self._prose_buf = parts[-1]
        elif clean.endswith(("।", "॥", "?", "!")):
            clauses.append(clean.strip())
            self._prose_buf = ""
        return clauses

    def feed(self, chunk: str) -> list[str]:
        """Consume sanitized OpenUI Lang delta and return completed spoken clauses."""
        out_clauses: list[str] = []

        for ch in chunk:
            if not self._in_string:
                self._line_buf += ch
                if ch == "\n" and not self._call_stack:
                    self._line_buf = ""
                    continue
                if ch == "(":
                    comp_name = self._detect_call_name()
                    self._call_stack.append(
                        [comp_name, 0, self._bracket_depth, self._brace_depth]
                    )
                    self._line_buf = ""
                    continue
                if ch == ")":
                    if self._call_stack:
                        self._call_stack.pop()
                    self._line_buf = ""
                    continue
                if ch == "[":
                    self._bracket_depth += 1
                elif ch == "]":
                    self._bracket_depth = max(0, self._bracket_depth - 1)
                elif ch == "{":
                    self._brace_depth += 1
                elif ch == "}":
                    self._brace_depth = max(0, self._brace_depth - 1)
                elif ch == "," and self._call_stack:
                    top = self._call_stack[-1]
                    if (
                        self._bracket_depth == top[2]
                        and self._brace_depth == top[3]
                    ):
                        top[1] += 1
                elif ch == '"':
                    self._in_string = True
                    self._escaped = False
                    self._capturing_prose = self._should_capture_current_arg()
                continue

            # Inside string literal
            if self._escaped:
                self._escaped = False
                decoded = "\n" if ch == "n" else ('"' if ch == '"' else ("\\" if ch == "\\" else ch))
                if self._capturing_prose:
                    self._prose_buf += decoded
                    out_clauses.extend(self._flush_clauses(force_end=False))
                continue

            if ch == "\\":
                self._escaped = True
                continue

            if ch == '"':
                self._in_string = False
                if self._capturing_prose:
                    out_clauses.extend(self._flush_clauses(force_end=True))
                self._capturing_prose = False
                continue

            if self._capturing_prose:
                self._prose_buf += ch
                out_clauses.extend(self._flush_clauses(force_end=False))

        return out_clauses

    def finalize(self) -> list[str]:
        return self._flush_clauses(force_end=True)


@dataclass(slots=True)
class OpenUIStreamResult:
    """Final materialized result after single-pass OpenUI streaming."""

    openui_text: str
    spoken_clauses: list[str] = field(default_factory=list)
    abstained: bool = False
    verified_citations: list[dict[str, object]] = field(default_factory=list)
    stripped_citations: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0


class OpenUIStreamProcessor:
    """Single-pass OpenUI Lang filter: emits verified ui_deltas and queues TTS clauses."""

    def __init__(
        self,
        chunks: list[RetrievedChunk],
        target_lang: str,
        on_ui_delta: Callable[[str], Awaitable[None]] | None = None,
        tts_queue: asyncio.Queue[str | None] | None = None,
    ) -> None:
        self.chunks = chunks
        self.target_lang = target_lang
        self._on_ui_delta = on_ui_delta
        self._tts_queue = tts_queue

        self.verifier = CitationVerifier(chunks)
        self._tts_extractor = _IncrementalOpenUITTSExtractor()
        self._spoken_clauses: list[str] = []

        self._prefix_buf = ""
        self._prefix_decided = False
        self._bracket_buf = ""
        self._in_bracket = False
        self._emitted_parts: list[str] = []
        self._line_start_fence_buf = ""

    async def _emit_sanitized(self, text: str) -> None:
        if not text:
            return
        self._emitted_parts.append(text)
        if self._on_ui_delta is not None:
            await self._on_ui_delta(text)
        clauses = self._tts_extractor.feed(text)
        for clause in clauses:
            self._spoken_clauses.append(clause)
            if self._tts_queue is not None:
                await self._tts_queue.put(clause)

    async def _process_text_stream(self, raw_chunk: str) -> None:
        """Scan chunk with bracket lookahead and strip stray markdown code-fence lines."""
        # Strip closing ``` fence lines cleanly before emitting OpenUI DSL
        cleaned_chunk = re.sub(r"(?:^|\n)```[a-zA-Z0-9_-]*\s*(?=\n|$)", "", raw_chunk)
        if not cleaned_chunk:
            return

        out_now: list[str] = []

        for ch in cleaned_chunk:
            if not self._in_bracket:
                if ch == "[":
                    self._in_bracket = True
                    self._bracket_buf = "["
                else:
                    out_now.append(ch)
            else:
                self._bracket_buf += ch
                if ch == "]":
                    sanitized = self.verifier.sanitize_text(self._bracket_buf)
                    out_now.append(sanitized)
                    self._bracket_buf = ""
                    self._in_bracket = False
                elif len(self._bracket_buf) > 140 or ch in ("\n", "["):
                    # Not a citation bracket (e.g., OpenUI array `[metrics]`) -> flush immediately
                    out_now.append(self._bracket_buf[:-1])
                    if ch == "[":
                        self._bracket_buf = "["
                    else:
                        out_now.append(ch)
                        self._bracket_buf = ""
                        self._in_bracket = False

        if out_now:
            await self._emit_sanitized("".join(out_now))

    @staticmethod
    def _strip_leading_fence(buf: str) -> tuple[str, bool]:
        """Strip opening ```lang line if present; return (cleaned, ready_to_decide)."""
        stripped = buf.lstrip()
        if not stripped.startswith("```"):
            return buf, False
        nl_idx = stripped.find("\n")
        if nl_idx == -1:
            return buf, False
        return stripped[nl_idx + 1 :], True

    async def consume(self, delta_stream: AsyncIterator[Any]) -> OpenUIStreamResult:
        """Consume LLMDelta stream, returning materialized OpenUI output and telemetry."""
        tokens_in = 0
        tokens_out = 0
        raw_accum = ""
        abstained_stage2 = False

        try:
            async for delta in delta_stream:
                if delta.done:
                    tokens_in = delta.tokens_in or tokens_in
                    tokens_out = delta.tokens_out or tokens_out
                    continue

                txt = delta.text or ""
                if not txt:
                    continue
                raw_accum += txt

                if not self._prefix_decided:
                    self._prefix_buf += txt
                    maybe_unwrapped, was_fenced = self._strip_leading_fence(self._prefix_buf)
                    if self._prefix_buf.lstrip().startswith("```") and not was_fenced:
                        continue
                    if was_fenced:
                        self._prefix_buf = maybe_unwrapped
                    stripped_prefix = self._prefix_buf.lstrip()
                    if stripped_prefix.startswith("INSUFFICIENT_EVIDENCE"):
                        abstained_stage2 = True
                        self._prefix_decided = True
                        break
                    # Wait only until either root = appears or buffer exceeds abstention token length
                    if stripped_prefix.startswith("root =") or len(stripped_prefix) >= 24:
                        self._prefix_decided = True
                        await self._process_text_stream(self._prefix_buf)
                        self._prefix_buf = ""
                    continue

                await self._process_text_stream(txt)

            if not self._prefix_decided and self._prefix_buf:
                maybe_unwrapped, was_fenced = self._strip_leading_fence(self._prefix_buf)
                if was_fenced:
                    self._prefix_buf = maybe_unwrapped
                if self._prefix_buf.lstrip().startswith("INSUFFICIENT_EVIDENCE"):
                    abstained_stage2 = True
                else:
                    await self._process_text_stream(self._prefix_buf)
                    self._prefix_buf = ""

            if not abstained_stage2:
                raw_clean, was_fenced = self._strip_leading_fence(raw_accum)
                check_src = raw_clean if was_fenced else raw_accum
                if check_src.lstrip().startswith("INSUFFICIENT_EVIDENCE"):
                    abstained_stage2 = True

            if abstained_stage2:
                closest_docs = [c.doc_name for c in self.chunks]
                openui_abstention, tts_msg = build_abstention_openui(
                    self.target_lang, closest_docs
                )
                self._emitted_parts = [openui_abstention]
                self._spoken_clauses = [tts_msg]
                if self._on_ui_delta is not None:
                    await self._on_ui_delta(openui_abstention)
                if self._tts_queue is not None:
                    await self._tts_queue.put(tts_msg)
                return OpenUIStreamResult(
                    openui_text=openui_abstention,
                    spoken_clauses=self._spoken_clauses,
                    abstained=True,
                    verified_citations=[],
                    stripped_citations=self.verifier.stripped_citations,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                )

            if self._in_bracket and self._bracket_buf:
                await self._emit_sanitized(self._bracket_buf)
                self._bracket_buf = ""
                self._in_bracket = False

            for tail_clause in self._tts_extractor.finalize():
                self._spoken_clauses.append(tail_clause)
                if self._tts_queue is not None:
                    await self._tts_queue.put(tail_clause)

            final_text = "".join(self._emitted_parts)
            if not self._spoken_clauses and final_text.strip():
                from app.voice.tts import sanitize_for_speech

                fallback_spoken = sanitize_for_speech(final_text)
                if fallback_spoken:
                    self._spoken_clauses.append(fallback_spoken)
                    if self._tts_queue is not None:
                        await self._tts_queue.put(fallback_spoken)

            return OpenUIStreamResult(
                openui_text=final_text,
                spoken_clauses=self._spoken_clauses,
                abstained=False,
                verified_citations=self.verifier.verified_citations,
                stripped_citations=self.verifier.stripped_citations,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
            )
        finally:
            if self._tts_queue is not None:
                await self._tts_queue.put(None)
