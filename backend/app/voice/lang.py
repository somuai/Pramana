"""Multilingual script & query language detector for English, Hindi, and Bengali."""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

SupportedLang = Literal["en", "hi", "bn"]

_EXPLICIT_HI_RE = re.compile(
    r"(\b(?:in\s+hindi|to\s+hindi|into\s+hindi|hindi\s+me(?:in|n)?|hindi\s+main|in\s+hinglish)\b"
    r"|हिंदी\s+में|हिन्दी\s+में|হিন্দিতে)",
    re.IGNORECASE | re.UNICODE,
)
_EXPLICIT_BN_RE = re.compile(
    r"(\b(?:in\s+bengali|to\s+bengali|into\s+bengali|in\s+bangla|to\s+bangla|bangla(?:y|\s+te|\s+me(?:in)?)|bengali\s+me(?:in)?)\b"
    r"|বাংলায়|বাংলাতে|বাংলা\s+ভাষায়|बंगाली\s+में|बांग्ला\s+में)",
    re.IGNORECASE | re.UNICODE,
)
_EXPLICIT_EN_RE = re.compile(
    r"(\b(?:in\s+english|to\s+english|into\s+english|english\s+me(?:in|n)?|angrezi\s+me(?:in)?)\b"
    r"|(?:अंग्रेज़ी|अंग्रेजी|अंगरेजी|इंग्लिश)\s+में|ইংরেজিতে)",
    re.IGNORECASE | re.UNICODE,
)

# Unambiguous romanized Hinglish & Banglish vocabulary (zero overlap with English enterprise terms).
_HINGLISH_MARKERS = frozenset({
    "mujhe", "mujhko", "samajh", "samjhao", "samjha", "samjhaiye", "nahi", "nhi",
    "aaya", "aayi", "aasan", "saral", "bhasha", "batao", "bataiye", "kaise",
    "kyun", "kyon", "kya", "matlab", "kripya", "dubara", "dobara", "chahiye",
    "iska", "iski", "iske", "mein", "kijiye", "accha", "theek", "phir", "fir",
    "tathya", "niyam", "udaharan", "misaal",
})
_BANGLISH_MARKERS = frozenset({
    "ami", "amake", "amar", "bujhte", "parini", "parchina", "bujhini", "bujhiye",
    "bujhao", "sohoj", "shohoj", "bhashay", "kore", "banglay", "mane", "abar",
    "ektu", "dekhao", "keno", "kemon", "tumi", "tomar", "ache", "koro", "hobe",
    "bolun", "koto", "kothay", "bujhlam", "udahoron",
})
_STRONG_SINGLE_HINGLISH = frozenset({
    "samjhao", "samjhaiye", "bataiye", "dubara", "dobara", "kripya", "aasan", "mujhko",
})
_STRONG_SINGLE_BANGLISH = frozenset({
    "bujhiye", "bujhini", "parini", "parchina", "banglay", "shohoj", "bolun", "bujhao", "amake",
})


def detect_explicit_language_request(text: str) -> SupportedLang | None:
    """Detect if the user explicitly requested output in English, Hindi, or Bengali."""
    clean = unicodedata.normalize("NFC", text or "").strip()
    if not clean:
        return None
    if _EXPLICIT_BN_RE.search(clean):
        return "bn"
    if _EXPLICIT_HI_RE.search(clean):
        return "hi"
    if _EXPLICIT_EN_RE.search(clean):
        return "en"
    return None


def detect_query_language(text: str, override: str | None = None) -> SupportedLang:
    """Detect EN / HI / BN across scripts, explicit language requests, and Hinglish/Banglish."""
    if override in ("en", "hi", "bn"):
        return override  # type: ignore[return-value]

    clean = unicodedata.normalize("NFC", text or "")
    explicit = detect_explicit_language_request(clean)
    if explicit is not None:
        return explicit

    devanagari = 0
    bengali = 0
    for ch in clean:
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:
            devanagari += 1
        elif 0x0980 <= cp <= 0x09FF:
            bengali += 1

    if devanagari > 0 and devanagari >= bengali:
        return "hi"
    if bengali > 0:
        return "bn"

    words = re.findall(r"[a-z]+", clean.lower())
    if words:
        word_set = set(words)
        hi_hits = sum(1 for w in words if w in _HINGLISH_MARKERS)
        bn_hits = sum(1 for w in words if w in _BANGLISH_MARKERS)
        has_strong_hi = bool(word_set & _STRONG_SINGLE_HINGLISH)
        has_strong_bn = bool(word_set & _STRONG_SINGLE_BANGLISH)
        if (bn_hits >= 2 or has_strong_bn) and bn_hits >= hi_hits:
            return "bn"
        if hi_hits >= 2 or has_strong_hi:
            return "hi"

    return "en"
