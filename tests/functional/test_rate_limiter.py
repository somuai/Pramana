"""Functional & integration tests for Redis Lua sliding-window HTTP/WS rate limiting."""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import time
import uuid

import httpx
import pytest
import redis.asyncio as aioredis
from redis.exceptions import ConnectionError as RedisConnectionError
import websockets

from app.core.rate_limit import (
    CHAT_RULE,
    GENERAL_API_RULE,
    UPLOAD_RULE,
    SlidingWindowRateLimiter,
    classify_http_route,
)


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


class _FailingRedis:
    async def eval(self, *args, **kwargs):
        raise RedisConnectionError("Simulated Redis outage")


def test_route_classification_quotas() -> None:
    assert classify_http_route("POST", "/api/documents/upload") == UPLOAD_RULE
    assert classify_http_route("POST", "/api/chat") == CHAT_RULE
    assert classify_http_route("GET", "/api/documents") == GENERAL_API_RULE
    assert classify_http_route("GET", "/api/sessions") == GENERAL_API_RULE
    assert classify_http_route("GET", "/health") is None
    assert classify_http_route("OPTIONS", "/api/chat") is None


@pytest.mark.asyncio
async def test_sliding_window_lua_and_window_expiry_with_real_redis() -> None:
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    redis_client = aioredis.from_url(redis_url, decode_responses=True)
    prefix = f"rltest:{uuid.uuid4().hex[:8]}"
    limiter = SlidingWindowRateLimiter(
        redis_client,
        enabled=True,
        benchmark_bypass_token="bench-secret-xyz",
        key_prefix=prefix,
    )
    headers = {"X-API-Key": f"key-{uuid.uuid4().hex}"}

    try:
        base_ms = 1_700_000_000_000
        # Upload limit is 15 / 60s
        for idx in range(15):
            dec = await limiter.check(
                UPLOAD_RULE, headers=headers, client_host="10.0.0.2", now_ms=base_ms + idx
            )
            assert dec.allowed is True
            assert dec.remaining == 14 - idx

        blocked = await limiter.check(
            UPLOAD_RULE, headers=headers, client_host="10.0.0.2", now_ms=base_ms + 20
        )
        assert blocked.allowed is False
        assert blocked.remaining == 0
        assert blocked.retry_after >= 1
        assert blocked.headers()["Retry-After"] == str(blocked.retry_after)

        # Partial slide past 60s window -> first 6 entries (0..5) expire, leaving 9 + 1 new = 10 -> 5 left
        partial_slide = await limiter.check(
            UPLOAD_RULE, headers=headers, client_host="10.0.0.2", now_ms=base_ms + 60_005
        )
        assert partial_slide.allowed is True
        assert partial_slide.remaining == 5

        # Full slide -> all prior entries expire
        after_window = await limiter.check(
            UPLOAD_RULE, headers=headers, client_host="10.0.0.2", now_ms=base_ms + 125_000
        )
        assert after_window.allowed is True
        assert after_window.remaining == 14

        # Wrong benchmark token must NOT bypass; matching secret MUST bypass
        wrong_bypass = await limiter.check(
            UPLOAD_RULE,
            headers={"X-API-Key": headers["X-API-Key"], "X-Benchmark-Run": "wrong-token"},
            client_host="10.0.0.2",
            now_ms=base_ms + 125_001,
        )
        assert wrong_bypass.bypassed is False
        assert wrong_bypass.remaining == 13

        valid_bypass = await limiter.check(
            UPLOAD_RULE,
            headers={"X-API-Key": headers["X-API-Key"], "X-Benchmark-Run": "bench-secret-xyz"},
            client_host="10.0.0.2",
            now_ms=base_ms + 125_002,
        )
        assert valid_bypass.allowed is True
        assert valid_bypass.bypassed is True
        assert valid_bypass.remaining == UPLOAD_RULE.limit
    finally:
        keys = await redis_client.keys(f"{prefix}:*")
        if keys:
            await redis_client.delete(*keys)
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_rate_limiter_fail_open_on_redis_connection_error_and_disabled() -> None:
    fail_limiter = SlidingWindowRateLimiter(_FailingRedis(), enabled=True)  # type: ignore[arg-type]
    dec = await fail_limiter.check(CHAT_RULE, headers={}, client_host="127.0.0.1")
    assert dec.allowed is True
    assert dec.fail_open is True
    assert dec.remaining == CHAT_RULE.limit

    disabled_limiter = SlidingWindowRateLimiter(None, enabled=False)
    dec_disabled = await disabled_limiter.check(CHAT_RULE, headers={}, client_host="127.0.0.1")
    assert dec_disabled.allowed is True
    assert dec_disabled.bypassed is True


@pytest.mark.asyncio
async def test_live_http_rate_limit_headers_429_and_benchmark_bypass() -> None:
    base_url = os.environ.get("TEST_API_BASE_URL", "http://127.0.0.1:8000")
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    api_key = f"rl-http-{uuid.uuid4().hex}"
    bypass_token = os.environ.get("BENCHMARK_BYPASS_TOKEN", "").strip()

    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        # General /api/* quota (180/60s)
        health_resp = await client.get("/api/health", headers={"X-API-Key": api_key})
        assert health_resp.status_code == 200
        assert health_resp.headers["X-RateLimit-Limit"] == "180"
        assert int(health_resp.headers["X-RateLimit-Remaining"]) == 179
        assert int(health_resp.headers["X-RateLimit-Reset"]) > 0

        # POST /api/documents/upload quota (15/60s) enforced before body validation completes
        for idx in range(15):
            r = await client.post("/api/documents/upload", headers={"X-API-Key": api_key})
            assert r.status_code != 429
            assert r.headers["X-RateLimit-Limit"] == "15"
            assert int(r.headers["X-RateLimit-Remaining"]) == 14 - idx

        over_upload = await client.post("/api/documents/upload", headers={"X-API-Key": api_key})
        assert over_upload.status_code == 429
        assert int(over_upload.headers["Retry-After"]) >= 1
        assert over_upload.headers["X-RateLimit-Limit"] == "15"
        assert over_upload.headers["X-RateLimit-Remaining"] == "0"

        # Secret X-Benchmark-Run header bypasses the throttled bucket cleanly
        if bypass_token:
            bypass_resp = await client.post(
                "/api/documents/upload",
                headers={"X-API-Key": api_key, "X-Benchmark-Run": bypass_token},
            )
            assert bypass_resp.status_code != 429

        # POST /api/chat quota (60/60s) -> 60 allowed, 61st returns 429 + Retry-After
        for _ in range(60):
            r = await client.post("/api/chat", headers={"X-API-Key": api_key}, json={})
            assert r.status_code != 429

        over_chat = await client.post("/api/chat", headers={"X-API-Key": api_key}, json={})
        assert over_chat.status_code == 429
        assert int(over_chat.headers["Retry-After"]) >= 1
        assert over_chat.headers["X-RateLimit-Limit"] == "60"

    # Cleanup test keys from Redis
    redis_client = aioredis.from_url(redis_url, decode_responses=True)
    try:
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
        await redis_client.delete(
            f"rl:api:apikey:{key_hash}",
            f"rl:upload:apikey:{key_hash}",
            f"rl:chat:apikey:{key_hash}",
        )
    finally:
        await redis_client.aclose()


@pytest.mark.asyncio
async def test_live_websocket_rate_limit_enforced_at_60_per_60s() -> None:
    redis_url = os.environ.get("REDIS_URL", "redis://redis:6379/0")
    api_key = f"rl-ws-{uuid.uuid4().hex}"
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    redis_key = f"rl:chat:apikey:{key_hash}"

    redis_client = aioredis.from_url(redis_url, decode_responses=True)
    try:
        # Pre-seed 59 recent calls in the current 60s window for this isolated API key
        now_ms = int(time.time() * 1000)
        mapping = {f"{now_ms}:{i}": now_ms - (i % 100) for i in range(59)}
        await redis_client.zadd(redis_key, mapping)
        await redis_client.pexpire(redis_key, 60_000)

        async with _ws_connect(_ws_url(), headers={"X-API-Key": api_key}) as ws:
            # Message #60 -> allowed (instant out-of-corpus Stage-1 abstain)
            await ws.send(
                json.dumps(
                    {
                        "type": "query",
                        "query": "zzz-nonexistent-quota-probe-xyz",
                        "lang": "en",
                        "voice_enabled": False,
                    }
                )
            )
            got_done = False
            while not got_done:
                frame = json.loads(await ws.recv())
                if frame.get("type") == "done":
                    got_done = True

            # Message #61 within 60s -> blocked cleanly with 429 frame
            await ws.send(
                json.dumps(
                    {
                        "type": "query",
                        "query": "zzz-second-blocked-probe-xyz",
                        "lang": "en",
                        "voice_enabled": False,
                    }
                )
            )
            err_frame = json.loads(await ws.recv())
            assert err_frame["type"] == "error"
            assert err_frame["status_code"] == 429
            assert int(err_frame["retry_after"]) >= 1
    finally:
        await redis_client.delete(redis_key)
        await redis_client.aclose()
