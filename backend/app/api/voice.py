"""HTTP REST endpoints for speech-to-text (/api/voice/stt) and text-to-speech (/api/voice/tts)."""

from __future__ import annotations

import base64
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from app.voice.stt import STTService
from app.voice.tts import TTSService, sanitize_for_speech

router = APIRouter(prefix="/api/voice", tags=["voice"])


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=16000)
    lang: Literal["auto", "en", "hi", "bn"] = "en"


def _get_stt_service(request: Request) -> STTService:
    svc = getattr(request.app.state, "stt_service", None) or getattr(
        request.app.state, "stt", None
    )
    if svc is None:
        settings = getattr(request.app.state, "settings", None)
        svc = (
            STTService.from_settings(settings)
            if settings is not None
            else STTService(preload=False)
        )
        request.app.state.stt_service = svc
    return svc


def _get_tts_service(request: Request) -> TTSService:
    svc = getattr(request.app.state, "tts_service", None) or getattr(
        request.app.state, "tts", None
    )
    if svc is None:
        settings = getattr(request.app.state, "settings", None)
        svc = (
            TTSService.from_settings(settings)
            if settings is not None
            else TTSService()
        )
        request.app.state.tts_service = svc
    return svc


@router.post("/stt")
@router.post("/transcribe")
async def stt_endpoint(
    request: Request,
    file: UploadFile = File(...),
    lang: str | None = Form(default=None),
) -> dict:
    """Transcribe uploaded audio into text and detect language (en | hi | bn)."""
    resolved_lang = lang if lang is not None else request.query_params.get("lang")
    if resolved_lang is not None:
        resolved_lang = resolved_lang.strip().lower()
        if resolved_lang == "":
            resolved_lang = None
        elif resolved_lang not in ("auto", "en", "hi", "bn"):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported language hint '{resolved_lang}'. Expected auto, en, hi, or bn.",
            )

    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio file is empty.")

    stt_service = _get_stt_service(request)
    try:
        res = await stt_service.transcribe_bytes(
            audio_bytes=audio_bytes,
            filename=file.filename or "audio.webm",
            lang_hint=resolved_lang,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "text": res.text,
        "detected_lang": res.detected_lang,
        "duration_ms": res.duration_ms,
    }


@router.post("/tts")
async def tts_endpoint(request: Request, body: TTSRequest) -> dict:
    """Sanitize OpenUI/citation/markdown text and synthesize speech audio."""
    clean_text = sanitize_for_speech(body.text)
    tts_service = _get_tts_service(request)
    res = await tts_service.synthesize(clean_text, body.lang)
    return {
        "voice": res.voice,
        "mime_type": res.mime_type,
        "audio_b64": base64.b64encode(res.audio_bytes).decode("ascii"),
        "clean_text": res.clean_text if res.clean_text else clean_text,
    }
