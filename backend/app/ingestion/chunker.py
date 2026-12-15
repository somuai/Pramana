"""Recursive token-aware chunking with Contextual Retrieval headers."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import unicodedata

import tiktoken

from app.ingestion.parser import ParsedDocument


@dataclass(slots=True)
class ChunkPayload:
    """Single chunk ready for embedding and PostgreSQL insertion."""

    page_number: int
    section_title: str
    chunk_index: int
    content: str
    contextual_content: str
    token_count: int


@lru_cache(maxsize=1)
def _get_encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    """Count script-aware tokens without penalizing UTF-8 Devanagari/Bengali bytes."""
    clean = unicodedata.normalize("NFC", text)
    if not clean:
        return 0
    indic_chars = sum(1 for ch in clean if 0x0900 <= ord(ch) <= 0x09FF)
    if indic_chars == 0:
        return len(_get_encoding().encode(clean))
    # BPE byte-level cl100k_base expands Indic chars 3x more than SentencePiece E5/XLM-R.
    non_indic = "".join(ch if not (0x0900 <= ord(ch) <= 0x09FF) else " " for ch in clean)
    indic_tokens = int(round(indic_chars * 0.55))
    return len(_get_encoding().encode(non_indic)) + indic_tokens


def _split_recursive(text: str, max_tokens: int) -> list[str]:
    """Split text recursively along paragraphs, lines, sentences, or whole words."""
    clean = unicodedata.normalize("NFC", text).strip()
    if not clean:
        return []
    if count_tokens(clean) <= max_tokens:
        return [clean]

    separators = ["\n\n", "\n", "। ", ". ", "? ", "! ", " "]
    for sep in separators:
        if sep not in clean:
            continue
        parts = [p.strip() for p in clean.split(sep) if p.strip()]
        if len(parts) <= 1:
            continue

        grouped: list[str] = []
        current = ""
        joiner = sep if sep.strip() else " "
        for part in parts:
            candidate = f"{current}{joiner}{part}".strip() if current else part
            if count_tokens(candidate) <= max_tokens:
                current = candidate
            else:
                if current:
                    grouped.append(current)
                if count_tokens(part) > max_tokens:
                    grouped.extend(_split_recursive(part, max_tokens))
                    current = ""
                else:
                    current = part
        if current:
            grouped.append(current)
        if grouped:
            return grouped

    # Fallback whole-word or grapheme-safe split (never cut mid-UTF-8/Indic word)
    words = clean.split()
    if len(words) > 1:
        out_words: list[str] = []
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip() if cur else w
            if count_tokens(cand) <= max_tokens or not cur:
                cur = cand
            else:
                out_words.append(cur)
                cur = w
        if cur:
            out_words.append(cur)
        return out_words
    return [clean]


def _apply_overlap(pieces: list[str], overlap_tokens: int) -> list[str]:
    """Prepend complete trailing words from the preceding chunk (never slicing mid-word)."""
    if len(pieces) <= 1 or overlap_tokens <= 0:
        return pieces

    overlapped: list[str] = [pieces[0]]
    for idx in range(1, len(pieces)):
        prev_words = pieces[idx - 1].split()
        tail_words: list[str] = []
        acc = 0
        for w in reversed(prev_words):
            w_toks = max(1, count_tokens(w))
            if tail_words and acc + w_toks > overlap_tokens:
                break
            tail_words.append(w)
            acc += w_toks
        tail = " ".join(reversed(tail_words)).strip()
        merged = f"{tail} {pieces[idx]}".strip() if tail else pieces[idx]
        overlapped.append(merged)
    return overlapped


def chunk_document(
    parsed: ParsedDocument,
    chunk_tokens: int = 450,
    overlap_tokens: int = 60,
) -> list[ChunkPayload]:
    """Chunk parsed page sections and prepend Contextual Retrieval headers."""
    chunks: list[ChunkPayload] = []
    chunk_idx = 0

    for section in parsed.sections:
        # Leave headroom for contextual header inside ~450-token budget
        raw_pieces = _split_recursive(section.text, max_tokens=max(120, chunk_tokens - 30))
        pieces = _apply_overlap(raw_pieces, overlap_tokens=overlap_tokens)

        for piece in pieces:
            content = unicodedata.normalize("NFC", piece).strip()
            if not content:
                continue
            section_title = unicodedata.normalize("NFC", section.section_title).strip()
            doc_filename = unicodedata.normalize("NFC", parsed.filename).strip()
            header = (
                f"Document: {doc_filename} | "
                f"Page: {section.page_number} | "
                f"Section: {section_title}\n"
            )
            contextual = f"{header}{content}"
            chunks.append(
                ChunkPayload(
                    page_number=section.page_number,
                    section_title=section_title,
                    chunk_index=chunk_idx,
                    content=content,
                    contextual_content=contextual,
                    token_count=count_tokens(contextual),
                )
            )
            chunk_idx += 1

    return chunks
