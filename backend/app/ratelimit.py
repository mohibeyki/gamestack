"""A fixed-window rate limiter that counts hits in the database, so every serverless instance shares the counts.

Buckets are keyed by (route group, client IP, window number). The client IP is `request.client.host`: behind a
reverse proxy it is the real client only when uvicorn's proxy-headers handling is on (the Docker image passes
--proxy-headers). On Vercel (`settings.serverless`) the platform sets X-Real-IP, so that header is read instead.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from fastapi import HTTPException, Request

from . import ephemeral
from .config import get_settings

WINDOW = 60  # seconds


def client_ip(request: Request) -> str:
    if get_settings().serverless:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        header_ip = request.headers.get("x-real-ip", "").strip() or forwarded
        if header_ip:
            return header_ip
    return request.client.host if request.client else "unknown"


def reset() -> None:
    ephemeral.delete_prefix("rl:")


def check(ip: str, group: str, limit: int, now: float | None = None) -> int:
    """Record a hit; returns 0 when allowed, else the seconds until the window ends."""
    now = time.time() if now is None else now
    window = int(now // WINDOW)
    hits = ephemeral.incr(f"rl:{group}:{ip}:{window}", 2 * WINDOW)
    if hits <= limit:
        return 0
    return max(1, math.ceil((window + 1) * WINDOW - now))


def limit(group: str, per_minute: int) -> Callable[[Request], None]:
    """A route dependency: answer 429 with Retry-After once a client IP exceeds `per_minute` hits in the group."""

    def dependency(request: Request) -> None:
        wait = check(client_ip(request), group, per_minute)
        if wait:
            raise HTTPException(429, "Too many requests; try again shortly", headers={"Retry-After": str(wait)})

    return dependency


AUTH = limit("auth", 10)  # the sign-in start and callback routes
STORE_ACTION = limit("store", 10)  # sync start, credential tests, connect/PUT credentials
IGDB = limit("igdb", 60)  # IGDB search and add-game
