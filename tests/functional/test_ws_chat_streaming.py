"""Functional E2E tests for WebSocket /ws/chat streaming, barge_in, and pipeline_mode override."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import os

import pytest
import websockets


def _ws_url() -> str:
    base = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/ws/chat"
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + "/ws/chat"
    return base + "/ws/chat"


def _ws_connect(url: str, headers: dict[str, str] | None = None):
    if not headers:
        return websockets.connect(url)
    sig = inspect.signature(websockets.connect)
    if "additional_headers" in sig.parameters:
        return websockets.connect(url, additional_headers=headers)
    return websockets.connect(url, extra_headers=headers)


@pytest.mark.asyncio
async def test_ws_chat_full_streaming_frame_sequence() -> None:
    url = _ws_url()
    frames: list[dict] = []

    async with _ws_connect(url) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "query",
                    "query": "What is the privileged admin SSO session lifetime and FIDO2 MFA policy?",
                    "lang": "en",
                    "pipeline_mode": "optimized",
                    "voice_enabled": True,
                }
            )
        )

        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=30.0)
            msg = json.loads(raw)
            frames.append(msg)
            if msg.get("type") == "done":
                break

    frame_types = [f.get("type") for f in frames]
    assert "stage" in frame_types
    assert "citations" in frame_types
    assert "ui_delta" in frame_types
    assert "audio_chunk" in frame_types
    assert frame_types[-1] == "done"

    # Verify ordering: citations & ui_delta precede done
    first_citations = frame_types.index("citations")
    first_ui_delta = frame_types.index("ui_delta")
    done_idx = len(frame_types) - 1
    assert first_citations < done_idx
    assert first_ui_delta < done_idx

    # Verify OpenUI deltas form OpenUI 1.0 Stack root
    ui_text = "".join(f.get("delta", "") for f in frames if f.get("type") == "ui_delta")
    assert "Stack(" in ui_text

    # Verify audio chunks are sequential, valid base64, and never speak OpenUI DSL or citations
    audio_frames = [f for f in frames if f.get("type") == "audio_chunk"]
    assert [f["seq"] for f in audio_frames] == list(range(len(audio_frames)))
    for af in audio_frames:
        assert len(base64.b64decode(af["data_b64"])) > 0
        assert af.get("mime_type")
        clause = af.get("clause_text", "")
        assert "MarkDownRenderer" not in clause
        assert "CardHeader" not in clause
        assert "root =" not in clause
        assert "p. 1" not in clause

    done_frame = frames[-1]
    telemetry = done_frame.get("telemetry", {})
    assert telemetry.get("pipeline_mode") == "optimized"
    assert telemetry.get("ttfa_ms") is not None


@pytest.mark.asyncio
async def test_ws_chat_barge_in_cancellation_and_pipeline_mode_override() -> None:
    url = _ws_url()

    # 1. Verify X-Pipeline-Mode: baseline header override when JSON omits pipeline_mode
    header_frames: list[dict] = []
    async with _ws_connect(url, headers={"X-Pipeline-Mode": "baseline"}) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "query",
                    "query": "What are the Tier-0 RPO and RTO objectives for disaster recovery?",
                    "lang": "en",
                    "voice_enabled": False,
                }
            )
        )
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30.0))
            header_frames.append(msg)
            if msg.get("type") == "error":
                pytest.fail(f"Unexpected WebSocket error frame: {msg}")
            if msg.get("type") == "done":
                break

    assert header_frames[-1]["telemetry"]["pipeline_mode"] == "baseline"
    assert header_frames[-1]["telemetry"]["cache_tier"] is None

    # 2. Verify JSON pipeline_mode override + barge_in cancels active TTS stream cleanly
    barge_frames: list[dict] = []
    barge_sent = False
    audio_chunks_after_barge = 0

    async with _ws_connect(url) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "query",
                    "query": "Explain quarterly failover drills, Sev-1 response SLAs, and Tier-0 RPO/RTO.",
                    "lang": "en",
                    "pipeline_mode": "baseline",
                    "voice_enabled": True,
                }
            )
        )
        while True:
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30.0))
            barge_frames.append(msg)
            mtype = msg.get("type")
            if mtype == "error":
                pytest.fail(f"Unexpected WebSocket error frame: {msg}")
            if mtype in ("audio_chunk", "ui_delta") and not barge_sent:
                await ws.send(json.dumps({"type": "barge_in"}))
                barge_sent = True
            elif barge_sent and mtype == "audio_chunk":
                audio_chunks_after_barge += 1
            if mtype == "done":
                break

    assert barge_sent is True
    assert barge_frames[-1]["type"] == "done"
    assert barge_frames[-1]["telemetry"]["pipeline_mode"] == "baseline"
    # At most 1 in-flight chunk queued right before barge_in frame was read
    assert audio_chunks_after_barge <= 1
