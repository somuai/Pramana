"""Multilingual voice (STT, TTS) and language detection package."""

from __future__ import annotations

from app.voice.lang import SupportedLang, detect_query_language
from app.voice.stt import STTResult, STTService
from app.voice.tts import (
    VOICE_MAP,
    TTSResult,
    TTSService,
    build_silent_wav_bytes,
    get_voice_for_lang,
    sanitize_for_speech,
)

__all__ = [
    "STTResult",
    "STTService",
    "SupportedLang",
    "TTSResult",
    "TTSService",
    "VOICE_MAP",
    "build_silent_wav_bytes",
    "detect_query_language",
    "get_voice_for_lang",
    "sanitize_for_speech",
]
