"""Atomic Redis Lua sliding-window API & WebSocket rate limiter."""

from __future__ import annotations

import hashlib
import hmac
import math
import time
import uuid
from dataclasses import dataclass
from typing import Mapping

import structlog
from fastapi import Request, WebSocket
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = structlog.get_logger(__name__)

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]

local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local current = tonumber(redis.call('ZCARD', key))

if current < limit then
    redis.call('ZADD', key, now_ms, member)
    redis.call('PEXPIRE', key, window_ms)
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local reset_ms = now_ms + window_ms
    if oldest and oldest[2] then
        reset_ms = tonumber(oldest[2]) + window_ms
    end
    return {1, limit - (current + 1), reset_ms, 0}
else
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local reset_ms = now_ms + window_ms
    if oldest and oldest[2] then
        reset_ms = tonumber(oldest[2]) + window_ms
    end
    local retry_ms = math.max(1000, reset_ms - now_ms)
    redis.call('PEXPIRE', key, window_ms)
    return {0, 0, reset_ms, math.ceil(retry_ms / 1000)}
end
"""


@dataclass(frozen=True)
class RateLimitRule:
    """Sliding-window quota definition for a route category."""

    name: str
    limit: int
    window_seconds: int = 60


UPLOAD_RULE = RateLimitRule(name="upload", limit=15, window_seconds=60)
CHAT_RULE = RateLimitRule(name="chat", limit=60, window_seconds=60)
GENERAL_API_RULE = RateLimitRule(name="api", limit=180, window_seconds=60)


@dataclass(frozen=True)
class RateLimitDecision:
    """Result of evaluating a sliding-window quota check."""

    allowed: bool
    rule: RateLimitRule
    remaining: int
    reset_epoch: int
    retry_after: int = 0
    bypassed: bool = False
    fail_open: bool = False

    def headers(self) -> dict[str, str]:
        """Build standard HTTP rate-limit headers (including Retry-After when throttled)."""
        hdrs = {
            "X-RateLimit-Limit": str(self.rule.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(self.reset_epoch),
        }
        if not self.allowed:
            hdrs["Retry-After"] = str(max(1, self.retry_after))
        return hdrs


def classify_http_route(method: str, path: str) -> RateLimitRule | None:
    """Classify an HTTP request into its sliding-window rule bucket, or None if exempt."""
    normalized_path = path.rstrip("/") or "/"
    upper_method = method.upper()
    if upper_method == "OPTIONS" or not normalized_path.startswith("/api"):
        return None
    if upper_method == "POST" and normalized_path == "/api/documents/upload":
        return UPLOAD_RULE
    if upper_method == "POST" and normalized_path == "/api/chat":
        return CHAT_RULE
    return GENERAL_API_RULE


def _get_header_ci(headers: Mapping[str, str], target: str) -> str:
    target_lower = target.lower()
    for k, v in headers.items():
        if k.lower() == target_lower:
            return str(v).strip()
    return ""


def resolve_client_identifier(headers: Mapping[str, str], client_host: str | None) -> str:
    """Resolve per-API-key or per-IP client identifier for Redis quota bucketing."""
    api_key = _get_header_ci(headers, "x-api-key")
    if api_key:
        digest = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
        return f"apikey:{digest}"

    forwarded_for = _get_header_ci(headers, "x-forwarded-for")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return f"ip:{first_ip}"

    return f"ip:{client_host or 'unknown'}"


class SlidingWindowRateLimiter:
    """Atomic Redis Lua sliding-window rate limiter with fail-open and benchmark bypass."""

    def __init__(
        self,
        redis_client: Redis | None,
        *,
        enabled: bool = True,
        benchmark_bypass_token: str = "",
        key_prefix: str = "rl",
    ) -> None:
        self._redis = redis_client
        self.enabled = enabled
        self.benchmark_bypass_token = benchmark_bypass_token.strip()
        self._key_prefix = key_prefix

    def _is_benchmark_bypass(self, headers: Mapping[str, str]) -> bool:
        if not self.benchmark_bypass_token:
            return False
        provided = _get_header_ci(headers, "x-benchmark-run")
        if not provided:
            return False
        return hmac.compare_digest(provided, self.benchmark_bypass_token)

    async def check(
        self,
        rule: RateLimitRule,
        *,
        headers: Mapping[str, str],
        client_host: str | None,
        now_ms: int | None = None,
    ) -> RateLimitDecision:
        """Evaluate and record one request against the rule's sliding window."""
        current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        default_reset = math.ceil((current_ms + rule.window_seconds * 1000) / 1000)

        if not self.enabled or self._is_benchmark_bypass(headers):
            return RateLimitDecision(
                allowed=True,
                rule=rule,
                remaining=rule.limit,
                reset_epoch=default_reset,
                retry_after=0,
                bypassed=True,
            )

        if self._redis is None:
            logger.warning("rate_limit_redis_missing_fail_open", bucket=rule.name)
            return RateLimitDecision(
                allowed=True,
                rule=rule,
                remaining=rule.limit,
                reset_epoch=default_reset,
                retry_after=0,
                fail_open=True,
            )

        client_id = resolve_client_identifier(headers, client_host)
        redis_key = f"{self._key_prefix}:{rule.name}:{client_id}"
        window_ms = rule.window_seconds * 1000
        member = f"{current_ms}:{uuid.uuid4().hex[:10]}"

        try:
            raw = await self._redis.eval(
                _SLIDING_WINDOW_LUA,
                1,
                redis_key,
                str(current_ms),
                str(window_ms),
                str(rule.limit),
                member,
            )
            allowed = bool(int(raw[0]))
            remaining = max(0, int(raw[1]))
            reset_epoch = math.ceil(int(raw[2]) / 1000)
            retry_after = max(0, int(raw[3]))
            return RateLimitDecision(
                allowed=allowed,
                rule=rule,
                remaining=remaining,
                reset_epoch=reset_epoch,
                retry_after=retry_after,
            )
        except (RedisError, ConnectionError, TimeoutError, OSError) as exc:
            logger.warning(
                "rate_limit_redis_fail_open",
                bucket=rule.name,
                client_id=client_id,
                error=str(exc),
            )
            return RateLimitDecision(
                allowed=True,
                rule=rule,
                remaining=rule.limit,
                reset_epoch=default_reset,
                retry_after=0,
                fail_open=True,
            )

    async def check_http(self, request: Request) -> RateLimitDecision | None:
        """Check an HTTP request if its route falls under an enforced rate-limit bucket."""
        rule = classify_http_route(request.method, request.url.path)
        if rule is None:
            return None
        client_host = request.client.host if request.client else None
        return await self.check(rule, headers=request.headers, client_host=client_host)

    async def check_ws_message(self, websocket: WebSocket) -> RateLimitDecision:
        """Check an incoming WebSocket query/audio_query frame against the chat 60/60s quota."""
        client_host = websocket.client.host if websocket.client else None
        return await self.check(
            CHAT_RULE,
            headers=websocket.headers,
            client_host=client_host,
        )
