"""Strict async Redis 7 client lifecycle and health helpers."""

from __future__ import annotations

import redis.asyncio as aioredis


def create_redis_client(redis_url: str) -> aioredis.Redis:
    """Create an async Redis client preserving raw bytes for fast binary payloads."""
    return aioredis.from_url(
        redis_url,
        encoding="utf-8",
        decode_responses=False,
        socket_connect_timeout=5.0,
        socket_timeout=5.0,
    )


async def check_redis_health(client: aioredis.Redis) -> bool:
    """Ping Redis asynchronously for /health readiness."""
    return bool(await client.ping())
