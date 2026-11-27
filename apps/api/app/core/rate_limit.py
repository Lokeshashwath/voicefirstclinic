"""Redis sliding-window rate limiting as a FastAPI dependency.

Fails open (logs an error) if Redis is unreachable, so an outage of the cache does not
lock every clinician out; account lockout in the database still protects logins.
"""

from __future__ import annotations

import ipaddress
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog
from fastapi import Request
from redis.exceptions import RedisError

from app.core.errors import RateLimited
from app.core.redis import get_redis

log = structlog.get_logger(__name__)


def client_ip(request: Request) -> str:
    # Uvicorn's --proxy-headers sets request.client from X-Forwarded-For behind Nginx.
    return request.client.host if request.client else "unknown"


def client_ip_address(request: Request) -> str | None:
    """The client IP for INET columns, or None when the peer is not an IP (proxies, test clients)."""
    try:
        return str(ipaddress.ip_address(client_ip(request)))
    except ValueError:
        return None


def rate_limit(
    name: str, *, limit: int, window_seconds: int, key: Literal["ip", "user"] = "ip"
) -> Callable[[Request], Awaitable[None]]:
    async def _dependency(request: Request) -> None:
        if key == "user":
            ident = str(getattr(request.state, "user_id", None) or client_ip(request))
        else:
            ident = client_ip(request)
        redis_key = f"rl:{name}:{ident}"
        now = time.time()
        try:
            redis = get_redis()
            async with redis.pipeline(transaction=True) as pipe:
                pipe.zremrangebyscore(redis_key, 0, now - window_seconds)
                pipe.zadd(redis_key, {f"{now}:{uuid.uuid4().hex[:8]}": now})
                pipe.zcard(redis_key)
                pipe.expire(redis_key, window_seconds)
                _, _, count, _ = await pipe.execute()
        except RedisError as exc:
            log.error("rate_limit_unavailable", limiter=name, error_type=type(exc).__name__)
            return
        if int(count) > limit:
            raise RateLimited(
                "Too many requests. Please wait and try again.",
                headers={"Retry-After": str(window_seconds)},
            )

    return _dependency
