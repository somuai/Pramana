"""Multilingual neural TTS, OpenUI/citation speech sanitization, and streaming hook."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import time
import wave
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import structlog

from app.voice.lang import SupportedLang, detect_query_language

if TYPE_CHECKING:
    from app.core.config import Settings

logger = structlog.get_logger(__name__)

VOICE_MAP: dict[SupportedLang, str] = {
    "en": "en-IN-NeerjaNeural",
    "hi": "hi-IN-SwaraNeural",
    "bn": "bn-IN-TanishaaNeural",
}

_OPENUI_COMPONENTS = {
    "Stack",
    "Card",
    "CardHeader",
    "TextContent",
    "MarkDownRenderer",
    "Callout",
    "TextCallout",
    "InlineHeader",
    "Table",
    "Col",
    "EditableTable",
    "BarChart",
    "HorizontalBarChart",
    "LineChart",
    "AreaChart",
    "PieChart",
    "RadarChart",
    "RadialChart",
    "SingleStackedBarChart",
    "ScatterChart",
    "ScatterSeries",
    "Series",
    "Slice",
    "Point",
    "Tabs",
    "TabItem",
    "Accordion",
    "AccordionItem",
    "Steps",
    "StepsItem",
    "Carousel",
    "Separator",
    "Modal",
    "Select",
    "SelectItem",
    "Form",
    "FormControl",
    "Label",
    "Input",
    "TextArea",
    "DatePicker",
    "Slider",
    "CheckBoxGroup",
    "CheckBoxItem",
    "RadioGroup",
    "RadioItem",
    "SwitchGroup",
    "SwitchItem",
    "Chips",
    "ChipItem",
    "OptionCards",
    "OptionCard",
    "Button",
    "Buttons",
    "IconButton",
    "TagBlock",
    "Tag",
    "Icon",
    "EntityList",
    "ListBlock",
    "ListItem",
    "SnippetCardBlock",
    "SnippetCardItem",
    "OverviewCardBlock",
    "OverviewCardItem",
    "ContextCardBlock",
    "ContextCardItem",
    "CompositeCardBlock",
    "CompositeCardItem",
    "VisualCardBlock",
    "VisualCardItem",
    "Text",
    "BoldText",
    "IconText",
    "ImageText",
    "ImageTextLarge",
    "MetricIndicatorInline",
    "MetricIndicatorWithStrikethrough",
    "Image",
    "ImageBlock",
    "ImageGallery",
    "CodeBlock",
    "FollowUpBlock",
    "FollowUpItem",
    "SectionBlock",
    "SectionItem",
    "AbstentionCallout",
    "AnswerProse",
    "ComparisonTable",
    "MetricGrid",
    "PolicyChecklist",
}
_OPENUI_SPEAKABLE_ARGS: dict[str, tuple[int, ...]] = {
    "MarkDownRenderer": (0,),
    "TextContent": (0,),
    "CardHeader": (0, 1),
    "Callout": (1, 2),
    "TextCallout": (1, 2),
    "AbstentionCallout": (0, 1),
    "AnswerProse": (0, 1),
}

_COMPONENT_ALT = "|".join(sorted(_OPENUI_COMPONENTS, key=len, reverse=True))
_COMPONENT_HEADER_RE = re.compile(
    rf"(?:^|(?<=\n)|(?<=\s))(?:[A-Za-z_]\w*\s*=\s*)?({_COMPONENT_ALT})\s*\("
)
_COMPONENT_NAME_RE = re.compile(rf"\b(?:{_COMPONENT_ALT})\b")
_ROOT_ASSIGN_RE = re.compile(r"(?:^|(?<=\s))root\s*=\s*", re.MULTILINE)
_CITATION_RE = re.compile(r"\[[^\[\],\n]+?,\s*p\.\s*\d+\]")
_SOURCE_REF_RE = re.compile(r"\[SOURCE\s+\d+[^\]]*\]")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_FENCE_RE = re.compile(r"```[A-Za-z0-9_-]*\n?|```")
_MD_HEADING_RE = re.compile(r"(?m)^\s{0,3}#{1,6}\s+")
_MD_QUOTE_RE = re.compile(r"(?m)^\s*>\s?")
_MD_BULLET_RE = re.compile(r"(?m)^\s*[-*+]\s+")
_MD_TOKEN_RE = re.compile(r"[`*_~]+")
_PUNCT_SPACE_RE = re.compile(r"\s+([.,।॥?!;:])")
_MULTI_SPACE_RE = re.compile(r"\s+")


def get_voice_for_lang(lang: str | None) -> str:
    """Resolve the Edge-TTS neural voice for en/hi/bn (defaults to en-IN-NeerjaNeural)."""
    normalized = (lang or "en").strip().lower()
    if normalized in VOICE_MAP:
        return VOICE_MAP[normalized]  # type: ignore[index]
    return VOICE_MAP["en"]


def _decode_openui_string(raw: str) -> str:
    stripped = raw.strip()
    if not (stripped.startswith('"') and stripped.endswith('"') and len(stripped) >= 2):
        return ""
    try:
        val = json.loads(stripped)
        return val if isinstance(val, str) else ""
    except json.JSONDecodeError:
        inner = stripped[1:-1]
        return (
            inner.replace('\\"', '"')
            .replace("\\n", " ")
            .replace("\\t", " ")
            .replace("\\\\", "\\")
        )


def _extract_openui_spoken_segments(text: str) -> str:
    """Replace OpenUI component calls with spoken prose args and drop non-spoken blocks."""
    if not _COMPONENT_HEADER_RE.search(text):
        return text

    out_parts: list[str] = []
    pos = 0
    n = len(text)

    while pos < n:
        m = _COMPONENT_HEADER_RE.search(text, pos)
        if not m:
            tail = text[pos:].strip()
            if tail:
                out_parts.append(tail)
            break

        prefix_gap = text[pos : m.start()].strip()
        if prefix_gap:
            out_parts.append(prefix_gap)

        comp_name = m.group(1)
        idx = m.end()  # right after '('
        paren_depth = 1
        bracket_depth = 0
        brace_depth = 0
        in_string = False
        escaped = False
        arg_start = idx
        args: list[str] = []

        while idx < n and paren_depth > 0:
            ch = text[idx]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                idx += 1
                continue

            if ch == '"':
                in_string = True
            elif ch == "(":
                paren_depth += 1
            elif ch == ")":
                paren_depth -= 1
                if paren_depth == 0:
                    args.append(text[arg_start:idx])
                    idx += 1
                    break
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]":
                bracket_depth = max(0, bracket_depth - 1)
            elif ch == "{":
                brace_depth += 1
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
            elif (
                ch == ","
                and paren_depth == 1
                and bracket_depth == 0
                and brace_depth == 0
            ):
                args.append(text[arg_start:idx])
                arg_start = idx + 1
            idx += 1

        if paren_depth > 0:
            # Incomplete/streaming component call: capture any finished string arg so far.
            args.append(text[arg_start:idx])

        speak_indices = _OPENUI_SPEAKABLE_ARGS.get(comp_name, ())
        extracted_args: list[str] = []
        for arg_idx in speak_indices:
            if arg_idx < len(args):
                decoded = _decode_openui_string(args[arg_idx]).strip()
                if decoded:
                    extracted_args.append(decoded)

        if extracted_args:
            joined = ""
            for seg in extracted_args:
                if not joined:
                    joined = seg
                elif joined.endswith((".", "!", "?", "।", "॥", ":", ";")):
                    joined = f"{joined} {seg}"
                else:
                    joined = f"{joined}. {seg}"
            out_parts.append(joined)

        pos = idx

    return "\n".join(out_parts)


def sanitize_for_speech(text: str) -> str:
    """Strip OpenUI Lang DSL syntax, [doc_name, p. X] citations, and markdown for TTS."""
    if not text or not text.strip():
        return ""

    cleaned = _extract_openui_spoken_segments(text)
    cleaned = _ROOT_ASSIGN_RE.sub("", cleaned)
    cleaned = re.sub(
        r"(?m)^\s*[A-Za-z_]\w*\s*=\s*(?=(?:"
        + "|".join(_OPENUI_COMPONENTS)
        + r")\b|\s*$)",
        "",
        cleaned,
    )
    cleaned = _COMPONENT_NAME_RE.sub("", cleaned)
    cleaned = _CITATION_RE.sub("", cleaned)
    cleaned = _SOURCE_REF_RE.sub("", cleaned)

    cleaned = _MD_FENCE_RE.sub(" ", cleaned)
    cleaned = _MD_IMAGE_RE.sub(r"\1", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = _MD_QUOTE_RE.sub("", cleaned)
    cleaned = _MD_BULLET_RE.sub("", cleaned)
    cleaned = _MD_TOKEN_RE.sub("", cleaned)

    cleaned = _PUNCT_SPACE_RE.sub(r"\1", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _wrap_pcm16_as_wav(
    pcm_bytes: bytes,
    sample_rate: int = 16000,
    channels: int = 1,
    sample_width: int = 2,
) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def build_silent_wav_bytes(duration_ms: int = 100, sample_rate: int = 16000) -> bytes:
    """Generate minimal valid silent 16-bit mono PCM WAV bytes for mock/fallback."""
    num_frames = max(1, int(sample_rate * duration_ms / 1000))
    silent_pcm = b"\x00\x00" * num_frames
    return _wrap_pcm16_as_wav(
        silent_pcm, sample_rate=sample_rate, channels=1, sample_width=2
    )


@dataclass(slots=True)
class TTSResult:
    """Synthesized speech audio payload and metadata."""

    voice: str
    mime_type: str
    audio_bytes: bytes
    clean_text: str


class TTSService:
    """Multilingual TTS supporting Edge-TTS, Gemini TTS, and offline-safe WAV fallback."""

    def __init__(
        self,
        provider: Literal["edge", "gemini", "mock"] | None = None,
        gemini_api_key: str | None = None,
        gemini_model: str = "gemini-3.8-flash-lite-tts",
    ) -> None:
        resolved_provider = provider or os.environ.get("TTS_PROVIDER", "edge")
        if resolved_provider not in ("edge", "gemini", "mock"):
            raise ValueError(f"Unsupported TTS_PROVIDER: {resolved_provider}")

        self.provider: Literal["edge", "gemini", "mock"] = resolved_provider  # type: ignore[assignment]
        self.gemini_api_key = (
            gemini_api_key
            if gemini_api_key is not None
            else os.environ.get("GEMINI_API_KEY", "")
        )
        self.gemini_model = gemini_model
        self._genai_client: Any = None

    @classmethod
    def from_settings(cls, settings: Settings) -> TTSService:
        """Instantiate TTSService from runtime Settings."""
        return cls(
            provider=settings.tts_provider,
            gemini_api_key=settings.gemini_api_key,
        )

    def _ensure_genai_client(self) -> Any:
        if self._genai_client is not None:
            return self._genai_client
        if not self.gemini_api_key.strip():
            raise RuntimeError(
                "TTS_PROVIDER=gemini requires a non-empty GEMINI_API_KEY."
            )
        import google.genai as genai

        self._genai_client = genai.Client(api_key=self.gemini_api_key)
        return self._genai_client

    async def _synthesize_edge(self, clean_text: str, voice: str) -> tuple[bytes, str]:
        import edge_tts

        communicate = edge_tts.Communicate(clean_text, voice)
        audio_parts: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data = chunk.get("data")
                if data:
                    audio_parts.append(data)

        audio = b"".join(audio_parts)
        if not audio:
            raise RuntimeError("edge-tts stream produced zero audio bytes.")
        return audio, "audio/mpeg"

    async def _synthesize_gemini(self, clean_text: str) -> tuple[bytes, str]:
        client = self._ensure_genai_client()
        # google-genai >= 3.8.0 Interactions API; zero deprecated sampling params.
        interaction = await client.aio.interactions.create(
            model=self.gemini_model,
            input=clean_text,
            generation_config={"response_modalities": ["AUDIO"]},
        )
        outputs = getattr(interaction, "outputs", None) or []
        for out in outputs:
            if getattr(out, "type", None) == "audio":
                raw = getattr(out, "data", None)
                mime_type = getattr(out, "mime_type", None) or "audio/wav"
                if isinstance(raw, str):
                    raw_bytes = base64.b64decode(raw)
                elif isinstance(raw, (bytes, bytearray)):
                    raw_bytes = bytes(raw)
                else:
                    continue
                if (
                    mime_type.startswith("audio/L16")
                    or mime_type == "audio/pcm"
                ) and not raw_bytes.startswith(b"RIFF"):
                    raw_bytes = _wrap_pcm16_as_wav(raw_bytes)
                    mime_type = "audio/wav"
                return raw_bytes, mime_type
        raise RuntimeError("Gemini TTS interaction produced no audio output.")

    async def synthesize(self, text: str, lang: str = "en") -> TTSResult:
        """Sanitize text and synthesize speech audio with graceful offline WAV fallback."""
        resolved_lang: str = lang
        if lang == "auto":
            resolved_lang = detect_query_language(text)

        voice = get_voice_for_lang(resolved_lang)
        clean_text = sanitize_for_speech(text)
        if not clean_text:
            return TTSResult(
                voice=voice,
                mime_type="audio/wav",
                audio_bytes=build_silent_wav_bytes(),
                clean_text="",
            )

        if self.provider == "mock":
            return TTSResult(
                voice=voice,
                mime_type="audio/wav",
                audio_bytes=build_silent_wav_bytes(),
                clean_text=clean_text,
            )

        if self.provider == "gemini":
            try:
                audio_bytes, mime_type = await self._synthesize_gemini(clean_text)
                return TTSResult(
                    voice=voice,
                    mime_type=mime_type,
                    audio_bytes=audio_bytes,
                    clean_text=clean_text,
                )
            except Exception as exc:
                logger.warning(
                    "tts_gemini_fallback_wav",
                    voice=voice,
                    error=str(exc),
                )
                return TTSResult(
                    voice=voice,
                    mime_type="audio/wav",
                    audio_bytes=build_silent_wav_bytes(),
                    clean_text=clean_text,
                )

        try:
            audio_bytes, mime_type = await self._synthesize_edge(clean_text, voice)
            return TTSResult(
                voice=voice,
                mime_type=mime_type,
                audio_bytes=audio_bytes,
                clean_text=clean_text,
            )
        except Exception as exc:
            logger.warning(
                "tts_edge_fallback_wav",
                voice=voice,
                error=str(exc),
            )
            return TTSResult(
                voice=voice,
                mime_type="audio/wav",
                audio_bytes=build_silent_wav_bytes(),
                clean_text=clean_text,
            )

    @staticmethod
    async def _next_clause(
        tts_queue: asyncio.Queue[str | None],
        cancel_event: asyncio.Event | None,
    ) -> tuple[bool, str | None]:
        if cancel_event is None:
            return False, await tts_queue.get()
        if cancel_event.is_set():
            return True, None

        get_task = asyncio.create_task(tts_queue.get())
        cancel_task = asyncio.create_task(cancel_event.wait())
        try:
            done, pending = await asyncio.wait(
                {get_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if cancel_task in done or cancel_event.is_set():
                return True, None
            return False, get_task.result()
        except BaseException:
            for t in (get_task, cancel_task):
                if not t.done():
                    t.cancel()
            await asyncio.gather(get_task, cancel_task, return_exceptions=True)
            raise

    async def _synthesize_cancellable(
        self,
        clause: str,
        lang: str,
        cancel_event: asyncio.Event | None,
    ) -> TTSResult | None:
        if cancel_event is None:
            return await self.synthesize(clause, lang)
        if cancel_event.is_set():
            return None

        synth_task = asyncio.create_task(self.synthesize(clause, lang))
        cancel_task = asyncio.create_task(cancel_event.wait())
        try:
            done, pending = await asyncio.wait(
                {synth_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            if cancel_task in done or cancel_event.is_set():
                return None
            return synth_task.result()
        except BaseException:
            for t in (synth_task, cancel_task):
                if not t.done():
                    t.cancel()
            await asyncio.gather(synth_task, cancel_task, return_exceptions=True)
            raise

    async def stream_tts_queue(
        self,
        tts_queue: asyncio.Queue[str | None],
        lang: str,
        on_audio_chunk: Callable[[int, str, bytes, str], Awaitable[None]],
        cancel_event: asyncio.Event | None = None,
    ) -> float | None:
        """Consume completed spoken clauses from tts_queue and emit ordered audio chunks.

        Returns TTFA in milliseconds for the first emitted audio chunk, or None if no
        chunk was emitted (empty stream or cancelled via barge-in).
        """
        t_start = time.perf_counter()
        ttfa_ms: float | None = None
        seq = 0

        try:
            while True:
                cancelled, clause = await self._next_clause(tts_queue, cancel_event)
                if cancelled or clause is None:
                    break
                if not clause.strip():
                    continue

                res = await self._synthesize_cancellable(clause, lang, cancel_event)
                if res is None:
                    break
                if not res.clean_text or not res.audio_bytes:
                    continue
                if cancel_event is not None and cancel_event.is_set():
                    break

                if ttfa_ms is None:
                    ttfa_ms = round((time.perf_counter() - t_start) * 1000.0, 2)

                await on_audio_chunk(seq, res.mime_type, res.audio_bytes, res.clean_text)
                seq += 1
        except asyncio.CancelledError:
            logger.info("tts_stream_cancelled", emitted_chunks=seq)
            raise

        return ttfa_ms
