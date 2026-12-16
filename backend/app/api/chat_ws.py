"""WebSocket /ws/chat endpoint for real-time streaming RAG + OpenUI + parallel TTS + barge-in."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import re
import uuid
from dataclasses import asdict
from typing import Any, Literal

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.logging import request_id_ctx
from app.generation.greeting import analyze_greeting
from app.generation.pipeline import run_rag_pipeline
from app.voice.lang import detect_explicit_language_request, detect_query_language
from app.voice.stt import STTService
from app.voice.tts import TTSService

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["chat-ws"])

_MIME_TO_FILENAME: dict[str, str] = {
    "audio/webm": "audio.webm",
    "audio/wav": "audio.wav",
    "audio/x-wav": "audio.wav",
    "audio/ogg": "audio.ogg",
    "audio/mpeg": "audio.mp3",
    "audio/mp3": "audio.mp3",
    "audio/mp4": "audio.mp4",
    "audio/m4a": "audio.m4a",
}


def _get_stt_service(websocket: WebSocket) -> STTService:
    svc = getattr(websocket.app.state, "stt_service", None) or getattr(
        websocket.app.state, "stt", None
    )
    if svc is None:
        settings = websocket.app.state.settings
        svc = STTService.from_settings(settings)
        websocket.app.state.stt_service = svc
    return svc


def _get_tts_service(websocket: WebSocket) -> TTSService:
    svc = getattr(websocket.app.state, "tts_service", None) or getattr(
        websocket.app.state, "tts", None
    )
    if svc is None:
        settings = websocket.app.state.settings
        svc = TTSService.from_settings(settings)
        websocket.app.state.tts_service = svc
    return svc


def _filename_for_mime(mime_type: str | None) -> str:
    if not mime_type:
        return "audio.webm"
    base_mime = mime_type.split(";", 1)[0].strip().lower()
    return _MIME_TO_FILENAME.get(base_mime, "audio.webm")


def _resolve_pipeline_mode(
    payload: dict[str, Any],
    header_mode: str | None,
    default_mode: Literal["optimized", "baseline"],
) -> Literal["optimized", "baseline"]:
    raw_mode = payload.get("pipeline_mode")
    if raw_mode in ("optimized", "baseline"):
        return raw_mode
    if header_mode in ("optimized", "baseline"):
        return header_mode  # type: ignore[return-value]
    return default_mode


@router.websocket("/ws/chat")
async def chat_websocket(websocket: WebSocket) -> None:
    """Handle streaming RAG queries, audio_query STT, parallel TTS, and barge_in."""
    await websocket.accept()
    send_lock = asyncio.Lock()

    raw_header_mode = websocket.headers.get("x-pipeline-mode")
    header_mode = raw_header_mode.strip().lower() if raw_header_mode else None

    active_turn_task: asyncio.Task[None] | None = None
    active_cancel_event: asyncio.Event | None = None
    active_tts_task: asyncio.Task[float | None] | None = None

    async def send_frame(frame: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(frame)

    async def cancel_active_tts() -> None:
        if active_cancel_event is not None:
            active_cancel_event.set()
        if active_tts_task is not None and not active_tts_task.done():
            active_tts_task.cancel()

    async def execute_turn(
        payload: dict[str, Any],
        cancel_event: asyncio.Event,
    ) -> None:
        nonlocal active_tts_task

        req_id = websocket.headers.get("x-request-id") or str(uuid.uuid4())
        token = request_id_ctx.set(req_id)
        tts_queue: asyncio.Queue[str | None] | None = None
        local_tts_task: asyncio.Task[float | None] | None = None

        try:
            msg_type = payload.get("type")
            settings = websocket.app.state.settings
            mode = _resolve_pipeline_mode(
                payload, header_mode, settings.pipeline_mode
            )
            raw_lang = str(payload.get("lang") or "auto").strip().lower()
            lang_override: str | None = (
                None if raw_lang in ("", "auto") else raw_lang
            )
            voice_enabled = bool(payload.get("voice_enabled", True))
            document_ids = payload.get("document_ids")
            if not isinstance(document_ids, list):
                document_ids = None
            raw_sid = payload.get("session_id")
            session_id = str(raw_sid).strip() if isinstance(raw_sid, str) and raw_sid.strip() else None
            raw_pref = payload.get("model_preference")
            model_preference = (
                raw_pref.strip().lower()
                if isinstance(raw_pref, str) and raw_pref.strip().lower() in ("auto", "bedrock", "gemini", "mock")
                else "auto"
            )

            if msg_type == "audio_query":
                audio_b64 = payload.get("audio_b64") or ""
                if not isinstance(audio_b64, str) or not audio_b64.strip():
                    await send_frame(
                        {"type": "error", "detail": "Missing audio_b64 payload."}
                    )
                    return

                await send_frame(
                    {
                        "type": "stage",
                        "stage": "stt",
                        "message": "Transcribing voice query",
                    }
                )
                audio_bytes = base64.b64decode(audio_b64)
                filename = _filename_for_mime(payload.get("mime_type"))
                stt_service = _get_stt_service(websocket)
                stt_res = await stt_service.transcribe_bytes(
                    audio_bytes=audio_bytes,
                    filename=filename,
                    lang_hint=lang_override,
                )
                await send_frame(
                    {
                        "type": "transcript",
                        "text": stt_res.text,
                        "detected_lang": stt_res.detected_lang,
                        "duration_ms": stt_res.duration_ms,
                    }
                )
                query_text = stt_res.text.strip()
                if not query_text:
                    await send_frame(
                        {
                            "type": "error",
                            "detail": "Speech transcription produced empty text.",
                        }
                    )
                    return
                if (
                    lang_override is None
                    and stt_res.detected_lang in ("hi", "bn")
                    and detect_explicit_language_request(query_text) is None
                ):
                    lang_override = stt_res.detected_lang
            else:
                query_text = str(payload.get("query") or "").strip()
                if not query_text or not re.sub(r"[\W_]+", "", query_text, flags=re.UNICODE):
                    await send_frame(
                        {"type": "error", "detail": "Please enter a clear question or select a document topic."}
                    )
                    return

            is_greeting, greeting_lang = analyze_greeting(query_text, lang_override)
            effective_lang = (
                greeting_lang
                if is_greeting
                else detect_query_language(query_text, lang_override)
            )

            if voice_enabled and not cancel_event.is_set():
                tts_queue = asyncio.Queue()
                tts_service = _get_tts_service(websocket)

                async def _on_audio_chunk(
                    seq: int,
                    mime_type: str,
                    audio_bytes: bytes,
                    clause_text: str,
                ) -> None:
                    if cancel_event.is_set():
                        return
                    await send_frame(
                        {
                            "type": "audio_chunk",
                            "seq": seq,
                            "mime_type": mime_type,
                            "data_b64": base64.b64encode(audio_bytes).decode("ascii"),
                            "clause_text": clause_text,
                        }
                    )

                local_tts_task = asyncio.create_task(
                    tts_service.stream_tts_queue(
                        tts_queue=tts_queue,
                        lang=effective_lang,
                        on_audio_chunk=_on_audio_chunk,
                        cancel_event=cancel_event,
                    )
                )
                active_tts_task = local_tts_task

            async def _on_stage(stage: str, message: str) -> None:
                await send_frame({"type": "stage", "stage": stage, "message": message})

            async def _on_citations(citations: list[dict[str, Any]]) -> None:
                await send_frame({"type": "citations", "citations": citations})

            async def _on_ui_delta(delta: str) -> None:
                await send_frame({"type": "ui_delta", "delta": delta})

            pipeline_res = await run_rag_pipeline(
                pool=websocket.app.state.db_pool,
                cache=websocket.app.state.cache,
                embedder=websocket.app.state.embedder,
                reranker=websocket.app.state.reranker,
                llm_provider=websocket.app.state.llm_provider,
                llm_providers=getattr(websocket.app.state, "llm_providers", None),
                settings=settings,
                query=query_text,
                lang_override=lang_override,
                pipeline_mode=mode,
                model_preference=model_preference,  # type: ignore[arg-type]
                document_ids=document_ids,
                session_id=session_id,
                on_stage=_on_stage,
                on_citations=_on_citations,
                on_ui_delta=_on_ui_delta,
                tts_queue=tts_queue,
            )

            ttfa_ms: float | None = None
            if local_tts_task is not None:
                try:
                    ttfa_ms = await local_tts_task
                except asyncio.CancelledError:
                    ttfa_ms = None

            telemetry_dict = asdict(pipeline_res.telemetry)
            telemetry_dict["ttfa_ms"] = ttfa_ms

            await send_frame(
                {
                    "type": "done",
                    "abstained": pipeline_res.telemetry.abstained,
                    "verified_citations": pipeline_res.verified_citations,
                    "stripped_citations": pipeline_res.stripped_citations,
                    "ttfa_ms": ttfa_ms,
                    "telemetry": telemetry_dict,
                }
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("ws_chat_turn_failed", error=str(exc))
            with contextlib.suppress(Exception):
                await send_frame({"type": "error", "detail": str(exc)})
        finally:
            if tts_queue is not None:
                with contextlib.suppress(Exception):
                    tts_queue.put_nowait(None)
            if local_tts_task is not None and not local_tts_task.done():
                local_tts_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await local_tts_task
            if active_tts_task is local_tts_task:
                active_tts_task = None
            request_id_ctx.reset(token)

    try:
        while True:
            payload = await websocket.receive_json()
            if not isinstance(payload, dict):
                await send_frame(
                    {"type": "error", "detail": "Invalid WebSocket JSON payload."}
                )
                continue

            msg_type = payload.get("type")
            if msg_type == "ping":
                await send_frame({"type": "pong", "ts": payload.get("ts")})
                continue

            if msg_type == "barge_in":
                await cancel_active_tts()
                if payload.get("cancel_stream") and active_turn_task is not None and not active_turn_task.done():
                    active_turn_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await active_turn_task
                continue

            if msg_type not in ("query", "audio_query"):
                await send_frame(
                    {
                        "type": "error",
                        "detail": f"Unsupported message type '{msg_type}'.",
                    }
                )
                continue

            rate_limiter = getattr(websocket.app.state, "rate_limiter", None)
            if rate_limiter is not None:
                decision = await rate_limiter.check_ws_message(websocket)
                if not decision.allowed:
                    await send_frame(
                        {
                            "type": "error",
                            "status_code": 429,
                            "detail": (
                                f"Rate limit exceeded for WebSocket chat. "
                                f"Retry after {decision.retry_after}s."
                            ),
                            "retry_after": decision.retry_after,
                        }
                    )
                    continue

            if active_turn_task is not None and not active_turn_task.done():
                await cancel_active_tts()
                active_turn_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await active_turn_task

            active_cancel_event = asyncio.Event()
            active_turn_task = asyncio.create_task(
                execute_turn(payload, active_cancel_event)
            )
    except WebSocketDisconnect:
        logger.info("ws_chat_disconnected")
    finally:
        await cancel_active_tts()
        if active_turn_task is not None and not active_turn_task.done():
            active_turn_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await active_turn_task
