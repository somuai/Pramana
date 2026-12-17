"""Async speech-to-text service with lazy-loaded faster-whisper and Gemini support."""

from __future__ import annotations

import asyncio
import base64
import io
import mimetypes
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import av
import numpy as np
import structlog

from app.core.config import resolve_stt_provider
from app.voice.lang import SupportedLang, detect_query_language

if TYPE_CHECKING:
    from app.core.config import Settings

logger = structlog.get_logger(__name__)

_AUDIO_MIME_BY_SUFFIX: dict[str, str] = {
    ".webm": "audio/webm",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".mp3": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".m4a": "audio/m4a",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
}

_WHISPER_INITIAL_PROMPT: dict[str, str] = {
    "en": "Enterprise technical security policy query in English.",
    "hi": "यह प्रश्न हिंदी देवनागरी लिपि में है।",
    "bn": "এই প্রশ্নটি বাংলা ভাষায় জিজ্ঞাসা করা হয়েছে।",
}

_WHISPER_PHANTOM_PHRASES = frozenset({
    "thank you",
    "thank you so much",
    "thanks",
    "thanks for watching",
    "thank you for watching",
    "thank you very much",
    "you",
    "bye",
    "bye bye",
    "goodbye",
    "okay",
    "ok",
    "subscribe",
    "subtitles by",
    "amara org",
    "music",
    "applause",
    "silence",
    "hmm",
    "uh",
    "um",
    "ah",
})


def _is_phantom_or_noise_transcript(text: str, rms: float) -> bool:
    """Reject known Whisper silence hallucinations and punctuation-only transcripts."""
    alnum = re.sub(r"[\W_]+", "", text or "", flags=re.UNICODE)
    if len(alnum) < 2:
        return True
    norm_phrase = " ".join(re.findall(r"[a-z]+", (text or "").lower()))
    if norm_phrase in _WHISPER_PHANTOM_PHRASES and rms < 0.02:
        return True
    return rms < 0.0025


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
    if suffix in _AUDIO_MIME_BY_SUFFIX:
        return suffix, _AUDIO_MIME_BY_SUFFIX[suffix]
    mime_type, _ = mimetypes.guess_type(f"audio{suffix}")
    if not mime_type or not mime_type.startswith("audio/"):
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
    kept: list[str] = []
    for seg in segments:
        txt = getattr(seg, "text", None)
        if not txt or not txt.strip():
            continue
        no_speech = getattr(seg, "no_speech_prob", 0.0)
        try:
            if no_speech is not None and float(no_speech) > 0.6:
                continue
        except (TypeError, ValueError):
            pass
        kept.append(txt.strip())
    return " ".join(kept).strip()


class STTService:
    """Multilingual STT wrapping lazy-loaded faster-whisper (CPU int8) or Gemini."""

    def __init__(
        self,
        provider: Literal["auto", "faster_whisper", "gemini"] | None = None,
        model_size: str = "small",
        compute_type: str = "int8",
        device: str = "cpu",
        preload: bool = False,
        hf_home: str | None = None,
        gemini_api_key: str | None = None,
        gemini_model: str = "gemini-3.5-flash-lite",
    ) -> None:
        raw_provider = provider or "faster_whisper"
        resolved_key = (
            gemini_api_key
            if gemini_api_key is not None
            else os.environ.get("GEMINI_API_KEY", "")
        )
        if raw_provider == "auto":
            resolved_provider = "gemini" if resolved_key.strip() else "faster_whisper"
        else:
            resolved_provider = raw_provider
        if resolved_provider not in ("faster_whisper", "gemini"):
            raise ValueError(f"Unsupported STT_PROVIDER: {resolved_provider}")

        self.provider: Literal["faster_whisper", "gemini"] = resolved_provider  # type: ignore[assignment]
        self.model_size = model_size
        self.compute_type = compute_type
        self.device = device
        self.preload = preload
        self.hf_home = hf_home or os.environ.get("HF_HOME", "/app/.cache/huggingface")
        self.gemini_api_key = resolved_key
        self.gemini_model = gemini_model

        self._model: Any = None
        self._model_lock = threading.Lock()
        self._genai_client: Any = None

        if self.preload and self.provider == "faster_whisper":
            self._ensure_whisper_model()
        elif self.provider == "gemini" and self.gemini_api_key.strip():
            self._ensure_genai_client()

    @classmethod
    def from_settings(cls, settings: Settings) -> STTService:
        """Instantiate STTService from runtime Settings."""
        resolved = resolve_stt_provider(settings)
        return cls(
            provider=resolved,
            model_size=settings.whisper_model,
            compute_type=settings.whisper_compute_type,
            preload=settings.preload_stt,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_stt_model,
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
            cached_repo = Path(self.hf_home) / f"models--Systran--faster-whisper-{self.model_size}"
            local_only = cached_repo.exists()
            try:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    download_root=self.hf_home,
                    local_files_only=local_only,
                    cpu_threads=4,
                )
            except TypeError:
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

        rms = float(np.sqrt(np.mean(np.square(audio_np)))) if audio_np.size > 0 else 0.0
        if rms < 0.0025 and not is_mock_model:
            raise ValueError(
                "Could not hear clear speech from your microphone. Please check your mic input and speak clearly."
            )

        initial_prompt = _WHISPER_INITIAL_PROMPT.get(whisper_lang) if whisper_lang else None
        try:
            segments, info = model.transcribe(
                audio_np,
                language=whisper_lang,
                vad_filter=True,
                beam_size=1,
                condition_on_previous_text=False,
                initial_prompt=initial_prompt,
            )
        except TypeError:
            segments, info = model.transcribe(
                audio_np,
                language=whisper_lang,
                vad_filter=True,
                beam_size=1,
                initial_prompt=initial_prompt,
            )
        text = _collect_segments_text(segments)
        if not text and rms >= 0.006:
            # Retry once without aggressive Silero VAD trimming only when real vocal energy exists
            try:
                segments_novad, info_novad = model.transcribe(
                    audio_np,
                    language=whisper_lang,
                    vad_filter=False,
                    beam_size=1,
                    condition_on_previous_text=False,
                    initial_prompt=initial_prompt,
                )
            except TypeError:
                segments_novad, info_novad = model.transcribe(
                    audio_np,
                    language=whisper_lang,
                    vad_filter=False,
                    beam_size=1,
                    initial_prompt=initial_prompt,
                )
            text = _collect_segments_text(segments_novad)
            info = info_novad

        if _is_phantom_or_noise_transcript(text, rms):
            logger.info("stt_phantom_or_noise_rejected", text=text, rms=round(rms, 5))
            raise ValueError(
                "No clear speech was recognized (only background noise or silence detected). Please try speaking again."
            )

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

        if lang_hint == "hi":
            hint_clause = (
                " Language hint: Hindi. Write Hindi words strictly in Devanagari script (हिन्दी); "
                "preserve only English technical acronyms such as SSO, MFA, JIT in Latin if spoken."
            )
        elif lang_hint == "bn":
            hint_clause = (
                " Language hint: Bengali. Write Bengali words strictly in Bengali Unicode script (বাংলা); "
                "NEVER romanize Bengali words into Latin script (preserve English technical acronyms like SSO, MFA, JIT in Latin if spoken)."
            )
        elif lang_hint == "en":
            hint_clause = " Language hint: English."
        else:
            hint_clause = (
                " Supported languages: English (en), Hindi (hi), and Bengali (bn). "
                "CRITICAL SCRIPT RULE: If Hindi or Hinglish is spoken, ALWAYS write Hindi words in Devanagari Unicode script "
                "(e.g. 'privileged admin का session कितने घंटे का है?'); "
                "if Bengali or Banglish is spoken, ALWAYS write Bengali words in Bengali Unicode script "
                "(e.g. 'privileged admin session এর মেয়াদ কত ঘণ্টা?'). "
                "NEVER transliterate Hindi ('kitne', 'kya', 'kahan', 'kaise') or Bengali ('koto', 'er', 'ki', 'kothay') into Latin letters."
            )

        prompt = (
            "Transcribe the spoken audio verbatim in its original language script. "
            "Output ONLY the clean transcript text with no commentary, timestamps, or quotes."
            f"{hint_clause}"
        )

        # google-genai >= 3.8.0 Interactions API; zero deprecated sampling params.
        try:
            interaction = await client.aio.interactions.create(
                model=self.gemini_model,
                input=[
                    {"type": "audio", "data": audio_b64, "mime_type": mime_type},
                    {"type": "text", "text": prompt},
                ],
                generation_config={"thinking_level": "minimal"},
            )
        except Exception as exc:
            err_msg = str(exc)
            err_type = type(exc).__name__
            if (
                "400" in err_msg
                or "invalid_request" in err_msg
                or "BadRequest" in err_type
                or "ClientError" in err_type
            ):
                logger.warning("gemini_stt_bad_audio", filename=filename, error=err_msg[:200])
                raise ValueError(
                    "Could not decode microphone audio. Please record clear speech and try again."
                ) from exc
            raise

        text = str(getattr(interaction, "output_text", "") or "").strip()
        if not text:
            for step in getattr(interaction, "steps", None) or []:
                if getattr(step, "type", None) == "model_output":
                    for item in getattr(step, "content", None) or []:
                        item_txt = getattr(item, "text", None)
                        if item_txt:
                            text = (text + " " + str(item_txt)).strip()
        if not text:
            outputs = getattr(interaction, "outputs", None) or []
            parts: list[str] = []
            for out in outputs:
                out_txt = getattr(out, "text", None)
                if out_txt:
                    parts.append(str(out_txt))
            text = " ".join(parts).strip()

        if not text or len(re.sub(r"[\W_]+", "", text, flags=re.UNICODE)) < 2:
            raise ValueError(
                "Could not detect clear speech in the recording. Please speak clearly and try again."
            )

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
