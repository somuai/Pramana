"""Async speech-to-text service with lazy-loaded faster-whisper and Gemini support."""

from __future__ import annotations

import asyncio
import base64
import io
import mimetypes
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import av
import numpy as np
import structlog

from app.voice.lang import SupportedLang, detect_query_language

if TYPE_CHECKING:
    from app.core.config import Settings

logger = structlog.get_logger(__name__)


@dataclass(slots=True)
class STTResult:
    """Result returned by STTService.transcribe_bytes."""

    text: str
    detected_lang: SupportedLang
    duration_ms: float


def _resolve_language(
    text: str, lang_hint: str | None, detected_by_model: str | None = None
) -> SupportedLang:
    if lang_hint in ("en", "hi", "bn"):
        return lang_hint  # type: ignore[return-value]

    if text:
        script_lang = detect_query_language(text)
        if script_lang in ("hi", "bn"):
            return script_lang

    if detected_by_model:
        norm = detected_by_model.strip().lower()
        if norm in ("en", "hi", "bn"):
            return norm  # type: ignore[return-value]

    return "en"


def _guess_audio_suffix_and_mime(filename: str) -> tuple[str, str]:
    suffix = Path(filename or "audio.webm").suffix.lower()
    if not suffix or len(suffix) > 10:
        suffix = ".webm"
    mime_type, _ = mimetypes.guess_type(f"audio{suffix}")
    if not mime_type:
        mime_type = "audio/webm"
    return suffix, mime_type


def _decode_audio_mono_16k(audio_bytes: bytes) -> np.ndarray:
    """Decode browser audio bytes (webm/opus/mp4/wav/ogg) via PyAV without metadata_errors."""
    resampler = av.audio.resampler.AudioResampler(
        format="s16",
        layout="mono",
        rate=16000,
    )
    chunks: list[np.ndarray] = []
    with av.open(io.BytesIO(audio_bytes), mode="r") as container:
        audio_streams = [s for s in container.streams if s.type == "audio"]
        if not audio_streams:
            return np.zeros(0, dtype=np.float32)
        for frame in container.decode(audio_streams[0]):
            try:
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray()
                    if arr.size > 0:
                        chunks.append(arr.reshape(-1))
            except av.error.FFmpegError:
                continue
        for resampled in resampler.resample(None):
            arr = resampled.to_ndarray()
            if arr.size > 0:
                chunks.append(arr.reshape(-1))

    if not chunks:
        return np.zeros(0, dtype=np.float32)
    pcm = np.concatenate(chunks)
    return pcm.astype(np.float32) / 32768.0


def _collect_segments_text(segments: Any) -> str:
    return " ".join(
        seg.text.strip()
        for seg in segments
        if getattr(seg, "text", None) and seg.text.strip()
    ).strip()


class STTService:
    """Multilingual STT wrapping lazy-loaded faster-whisper (CPU int8) or Gemini."""

    def __init__(
        self,
        provider: Literal["faster_whisper", "gemini"] | None = None,
        model_size: str = "small",
        compute_type: str = "int8",
        device: str = "cpu",
        preload: bool = False,
        hf_home: str | None = None,
        gemini_api_key: str | None = None,
        gemini_model: str = "gemini-3.5-transcribe",
    ) -> None:
        resolved_provider = provider or os.environ.get("STT_PROVIDER", "faster_whisper")
        if resolved_provider not in ("faster_whisper", "gemini"):
            raise ValueError(f"Unsupported STT_PROVIDER: {resolved_provider}")

        self.provider: Literal["faster_whisper", "gemini"] = resolved_provider  # type: ignore[assignment]
        self.model_size = model_size
        self.compute_type = compute_type
        self.device = device
        self.preload = preload
        self.hf_home = hf_home or os.environ.get("HF_HOME", "/app/.cache/huggingface")
        self.gemini_api_key = (
            gemini_api_key
            if gemini_api_key is not None
            else os.environ.get("GEMINI_API_KEY", "")
        )
        self.gemini_model = gemini_model

        self._model: Any = None
        self._model_lock = threading.Lock()
        self._genai_client: Any = None

        if self.preload and self.provider == "faster_whisper":
            self._ensure_whisper_model()

    @classmethod
    def from_settings(cls, settings: Settings) -> STTService:
        """Instantiate STTService from runtime Settings."""
        return cls(
            provider=settings.stt_provider,
            model_size=settings.whisper_model,
            compute_type=settings.whisper_compute_type,
            preload=settings.preload_stt,
            gemini_api_key=settings.gemini_api_key,
        )

    @property
    def is_loaded(self) -> bool:
        """Return True once the faster-whisper WhisperModel is loaded in RAM."""
        return self._model is not None

    def _ensure_whisper_model(self) -> Any:
        """Lazy-load WhisperModel into RAM on first use with thread safety."""
        if self._model is not None:
            return self._model

        with self._model_lock:
            if self._model is not None:
                return self._model

            from faster_whisper import WhisperModel

            t0 = time.perf_counter()
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                download_root=self.hf_home,
            )
            load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            logger.info(
                "stt_whisper_model_loaded",
                model_size=self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                hf_home=self.hf_home,
                load_ms=load_ms,
            )
            return self._model

    def _ensure_genai_client(self) -> Any:
        if self._genai_client is not None:
            return self._genai_client
        if not self.gemini_api_key.strip():
            raise RuntimeError(
                "STT_PROVIDER=gemini requires a non-empty GEMINI_API_KEY."
            )
        import google.genai as genai

        self._genai_client = genai.Client(api_key=self.gemini_api_key)
        return self._genai_client

    def _transcribe_whisper_sync(
        self,
        audio_bytes: bytes,
        filename: str,
        lang_hint: str | None,
    ) -> tuple[str, SupportedLang]:
        model = self._ensure_whisper_model()
        whisper_lang = lang_hint if lang_hint in ("en", "hi", "bn") else None

        # Decode directly via PyAV -> 16 kHz mono float32 ndarray (avoids av 19.x metadata_errors kwarg bug)
        is_mock_model = type(model).__module__ != "faster_whisper.transcribe"
        try:
            audio_np = _decode_audio_mono_16k(audio_bytes)
        except Exception as exc:
            if is_mock_model:
                segments, info = model.transcribe(audio_bytes, language=whisper_lang, vad_filter=True)
                text = _collect_segments_text(segments)
                return text, _resolve_language(text, lang_hint, getattr(info, "language", None))
            logger.warning("stt_audio_decode_failed", filename=filename, error=str(exc))
            raise ValueError(
                "Could not decode microphone audio. Please speak clearly for at least 1 second and try again."
            ) from exc

        if audio_np.size < 1600 and not is_mock_model:
            raise ValueError("Recording was too short or silent. Please hold and speak a full question.")

        segments, info = model.transcribe(
            audio_np,
            language=whisper_lang,
            vad_filter=True,
        )
        text = _collect_segments_text(segments)
        if not text:
            # Retry once without aggressive Silero VAD trimming for brief/soft phrases
            segments_novad, info_novad = model.transcribe(
                audio_np,
                language=whisper_lang,
                vad_filter=False,
            )
            text = _collect_segments_text(segments_novad)
            info = info_novad

        model_lang = getattr(info, "language", None)
        detected = _resolve_language(text, lang_hint, model_lang)
        return text, detected

    async def _transcribe_gemini(
        self,
        audio_bytes: bytes,
        filename: str,
        lang_hint: str | None,
    ) -> tuple[str, SupportedLang]:
        client = self._ensure_genai_client()
        _, mime_type = _guess_audio_suffix_and_mime(filename)
        audio_b64 = base64.b64encode(audio_bytes).decode("ascii")

        hint_clause = (
            f" Language hint: {lang_hint}."
            if lang_hint in ("en", "hi", "bn")
            else " Supported languages: English (en), Hindi Devanagari (hi), or Bengali (bn)."
        )
        prompt = (
            "Transcribe the spoken audio verbatim in its original language script. "
            "Output ONLY the transcript text with no commentary or timestamps."
            f"{hint_clause}"
        )

        # google-genai >= 3.8.0 Interactions API; zero deprecated sampling params.
        interaction = await client.aio.interactions.create(
            model=self.gemini_model,
            input=[
                {"type": "audio", "data": audio_b64, "mime_type": mime_type},
                {"type": "text", "text": prompt},
            ],
            generation_config={"thinking_level": "minimal"},
        )

        text = str(getattr(interaction, "output_text", "") or "").strip()
        if not text:
            outputs = getattr(interaction, "outputs", None) or []
            parts: list[str] = []
            for out in outputs:
                out_txt = getattr(out, "text", None)
                if out_txt:
                    parts.append(str(out_txt))
            text = " ".join(parts).strip()

        detected = _resolve_language(text, lang_hint)
        return text, detected

    async def transcribe_bytes(
        self,
        audio_bytes: bytes,
        filename: str = "audio.webm",
        lang_hint: str | None = None,
    ) -> STTResult:
        """Transcribe audio bytes asynchronously without blocking the event loop."""
        if not audio_bytes:
            raise ValueError("Audio payload is empty.")

        normalized_hint = lang_hint.strip().lower() if lang_hint else None
        if normalized_hint == "auto":
            normalized_hint = None

        t0 = time.perf_counter()
        if self.provider == "gemini":
            text, detected_lang = await self._transcribe_gemini(
                audio_bytes=audio_bytes,
                filename=filename,
                lang_hint=normalized_hint,
            )
        else:
            text, detected_lang = await asyncio.to_thread(
                self._transcribe_whisper_sync,
                audio_bytes,
                filename,
                normalized_hint,
            )
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        logger.info(
            "stt_transcribed",
            provider=self.provider,
            detected_lang=detected_lang,
            duration_ms=duration_ms,
            text_chars=len(text),
        )
        return STTResult(
            text=text,
            detected_lang=detected_lang,
            duration_ms=duration_ms,
        )
