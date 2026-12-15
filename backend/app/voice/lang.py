"""Multilingual script & query language detector for English, Hindi, and Bengali."""

from __future__ import annotations

from typing import Literal

SupportedLang = Literal["en", "hi", "bn"]


def detect_query_language(text: str, override: str | None = None) -> SupportedLang:
    """Detect EN / HI (Devanagari) / BN (Bengali), respecting explicit non-auto overrides."""
    if override in ("en", "hi", "bn"):
        return override  # type: ignore[return-value]

    devanagari = 0
    bengali = 0
    for ch in text:
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:
            devanagari += 1
        elif 0x0980 <= cp <= 0x09FF:
            bengali += 1

    if devanagari > 0 and devanagari >= bengali:
        return "hi"
    if bengali > 0:
        return "bn"
    return "en"
