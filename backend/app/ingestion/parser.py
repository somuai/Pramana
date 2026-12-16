"""Multilingual PDF (PyMuPDF) and UTF-8 TXT document parser."""

from __future__ import annotations

import asyncio
import math
import re
import statistics
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import fitz  # PyMuPDF


@dataclass(slots=True)
class PageSection:
    """Logical section slice within a 1-indexed document page."""

    page_number: int
    section_title: str
    text: str


class EncryptedPDFError(ValueError):
    """Raised when an uploaded PDF is password-protected or encrypted."""


class CorruptDocumentError(ValueError):
    """Raised when an uploaded file fails format or decode validation."""


class ScannedPDFNoTextError(ValueError):
    """Raised when an image-only PDF yields zero selectable text."""


@dataclass(slots=True)
class ParsedDocument:
    """Normalized representation of an ingested PDF or UTF-8 TXT document."""

    filename: str
    file_type: Literal["pdf", "txt"]
    page_count: int
    language: str
    sections: list[PageSection]


_PAGE_MARKER_RE = re.compile(
    r"^\s*(?:\[PAGE\s+(\d+)\]|={2,}\s*PAGE\s+(\d+)\s*={2,}|---\s*Page\s+(\d+)\s*---)\s*$",
    re.IGNORECASE,
)
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,4}\s+(.+?)\s*$")
_UPPER_HEADING_RE = re.compile(r"^\s*(?:SECTION\s+\d+[:.\-\s]+|[0-9]+(?:\.[0-9]+)*\s+)(.+)$", re.IGNORECASE)
_PAGE_NUM_NORM_RE = re.compile(r"\d+")


def detect_script_language(text: str) -> str:
    """Detect primary language ('en', 'hi', 'bn') via Unicode script codepoints."""
    devanagari = 0
    bengali = 0
    latin = 0
    for ch in text:
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:
            devanagari += 1
        elif 0x0980 <= cp <= 0x09FF:
            bengali += 1
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            latin += 1

    total = devanagari + bengali + latin
    if total == 0:
        return "en"
    if devanagari >= 10 and (devanagari / total) >= 0.15:
        return "hi"
    if bengali >= 10 and (bengali / total) >= 0.15:
        return "bn"
    return "en"


def _normalize_margin_line(line: str) -> str:
    """Normalize digits so 'Page 1 of 5' and 'Page 2 of 5' collapse identically."""
    collapsed = _PAGE_NUM_NORM_RE.sub("#", line.strip().lower())
    return re.sub(r"\s+", " ", collapsed)


def _detect_repeated_headers_footers(page_lines: list[list[str]]) -> set[str]:
    """Identify normalized top/bottom lines repeated across >=50% of multi-page PDFs."""
    num_pages = len(page_lines)
    if num_pages < 2:
        return set()

    threshold = 2 if num_pages == 2 else max(2, math.ceil(num_pages * 0.5))
    top_counts: Counter[str] = Counter()
    bottom_counts: Counter[str] = Counter()

    for lines in page_lines:
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        if not non_empty:
            continue
        top_norm = _normalize_margin_line(non_empty[0])
        bottom_norm = _normalize_margin_line(non_empty[-1])
        if len(top_norm) <= 100:
            top_counts[top_norm] += 1
        if len(bottom_norm) <= 100:
            bottom_counts[bottom_norm] += 1

    repeated: set[str] = set()
    for line_norm, count in top_counts.items():
        if count >= threshold and line_norm:
            repeated.add(line_norm)
    for line_norm, count in bottom_counts.items():
        if count >= threshold and line_norm:
            repeated.add(line_norm)
    return repeated


def _is_heading_line(
    text: str, font_size: float, is_bold: bool, median_size: float
) -> bool:
    clean = text.strip()
    if not clean or len(clean) > 110 or len(clean.split()) > 14:
        return False
    if clean.endswith((".", "।", "?", "!", ";", ",")):
        return False
    if font_size >= median_size * 1.15:
        return True
    if is_bold and len(clean.split()) <= 10 and not clean.endswith(":"):
        return True
    if _UPPER_HEADING_RE.match(clean) and len(clean.split()) <= 10:
        return True
    return False


def _parse_pdf_sync(filename: str, raw_bytes: bytes) -> ParsedDocument:
    """Synchronously extract 1-indexed pages and section titles using PyMuPDF."""
    if not raw_bytes.lstrip().startswith(b"%PDF-"):
        raise CorruptDocumentError(
            f"'{filename}' does not appear to be a valid PDF file."
        )
    try:
        doc = fitz.open(stream=raw_bytes, filetype="pdf")
    except Exception as exc:
        raise CorruptDocumentError(
            f"Could not open '{filename}'. The PDF may be corrupted."
        ) from exc

    try:
        if getattr(doc, "is_encrypted", False) or getattr(doc, "needs_pass", False):
            raise EncryptedPDFError(
                f"Password-protected PDF '{filename}' is not supported. Unlock the PDF and re-upload."
            )
        raw_page_dicts: list[dict] = []
        raw_page_lines: list[list[str]] = []
        all_font_sizes: list[float] = []

        for page in doc:
            page_dict = page.get_text("dict")
            raw_page_dicts.append(page_dict)
            lines_on_page: list[str] = []
            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    line_txt = "".join(s.get("text", "") for s in spans).strip()
                    if line_txt:
                        lines_on_page.append(line_txt)
                    for span in spans:
                        if span.get("text", "").strip() and span.get("size", 0) > 0:
                            all_font_sizes.append(float(span["size"]))
            raw_page_lines.append(lines_on_page)

        median_size = statistics.median(all_font_sizes) if all_font_sizes else 11.0
        repeated_margins = _detect_repeated_headers_footers(raw_page_lines)

        sections: list[PageSection] = []
        current_section = "Overview"
        full_text_parts: list[str] = []

        for page_idx, page_dict in enumerate(raw_page_dicts, start=1):
            page_line_records: list[tuple[str, float, bool]] = []
            for block in page_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    line_txt = unicodedata.normalize(
                        "NFC", "".join(s.get("text", "") for s in spans)
                    ).strip()
                    if not line_txt:
                        continue
                    sizes = [float(s.get("size", median_size)) for s in spans if s.get("text", "").strip()]
                    max_size = max(sizes) if sizes else median_size
                    is_bold = any(bool(int(s.get("flags", 0)) & 16) or "bold" in str(s.get("font", "")).lower() for s in spans)
                    page_line_records.append((line_txt, max_size, is_bold))

            # Strip repeated top/bottom header/footer lines
            if page_line_records and _normalize_margin_line(page_line_records[0][0]) in repeated_margins:
                page_line_records = page_line_records[1:]
            if page_line_records and _normalize_margin_line(page_line_records[-1][0]) in repeated_margins:
                page_line_records = page_line_records[:-1]

            buffer: list[str] = []
            for line_txt, line_size, is_bold in page_line_records:
                if _is_heading_line(line_txt, line_size, is_bold, median_size):
                    if buffer:
                        joined = "\n".join(buffer).strip()
                        if joined:
                            sections.append(
                                PageSection(
                                    page_number=page_idx,
                                    section_title=current_section,
                                    text=joined,
                                )
                            )
                            full_text_parts.append(joined)
                        buffer = []
                    current_section = line_txt.lstrip("# ").strip()
                else:
                    buffer.append(line_txt)

            if buffer:
                joined = "\n".join(buffer).strip()
                if joined:
                    sections.append(
                        PageSection(
                            page_number=page_idx,
                            section_title=current_section,
                            text=joined,
                        )
                    )
                    full_text_parts.append(joined)

        page_count = max(1, len(raw_page_dicts))
    finally:
        doc.close()

    total_extracted = sum(len(part.strip()) for part in full_text_parts)
    if not sections or total_extracted == 0:
        raise ScannedPDFNoTextError(
            f"No selectable text found in '{filename}' — scanned image-only PDFs require OCR before upload."
        )

    language = detect_script_language("\n".join(full_text_parts))
    return ParsedDocument(
        filename=filename,
        file_type="pdf",
        page_count=page_count,
        language=language,
        sections=sections,
    )


def _parse_txt_sync(filename: str, raw_bytes: bytes) -> ParsedDocument:
    """Parse UTF-8 TXT documents with [PAGE N] and Markdown/section headings."""
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    text = unicodedata.normalize("NFC", text)
    lines = text.splitlines()

    sections: list[PageSection] = []
    current_page = 1
    max_page = 1
    current_section = "Overview"
    buffer: list[str] = []

    def _flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            sections.append(
                PageSection(
                    page_number=current_page,
                    section_title=current_section,
                    text=body,
                )
            )
        buffer = []

    for raw_line in lines:
        line = raw_line.rstrip()
        page_match = _PAGE_MARKER_RE.match(line)
        if page_match:
            _flush()
            page_num = next(g for g in page_match.groups() if g is not None)
            current_page = max(1, int(page_num))
            max_page = max(max_page, current_page)
            continue

        md_match = _MD_HEADING_RE.match(line)
        if md_match:
            _flush()
            current_section = md_match.group(1).strip()
            continue

        sec_match = _UPPER_HEADING_RE.match(line)
        if sec_match and len(line.strip()) <= 95 and not line.strip().endswith((".", "।")):
            _flush()
            current_section = line.strip()
            continue

        buffer.append(line)

    _flush()
    all_text = "\n".join(s.text for s in sections)
    language = detect_script_language(all_text)
    return ParsedDocument(
        filename=filename,
        file_type="txt",
        page_count=max_page,
        language=language,
        sections=sections,
    )


async def parse_document(filename: str, raw_bytes: bytes) -> ParsedDocument:
    """Parse a PDF or UTF-8 TXT upload asynchronously."""
    normalized_name = unicodedata.normalize("NFC", filename)
    ext = Path(normalized_name).suffix.lower()
    if ext == ".pdf":
        return await asyncio.to_thread(_parse_pdf_sync, normalized_name, raw_bytes)
    if ext == ".txt":
        return await asyncio.to_thread(_parse_txt_sync, normalized_name, raw_bytes)
    raise ValueError(f"Unsupported file extension '{ext}'; only .pdf and .txt are supported.")
