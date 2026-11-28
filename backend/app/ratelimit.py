"""A tiny in-process sliding-window rate limiter (one process, so a dict and a lock are enough).

Buckets are keyed by (client IP, route group). The client IP is `request.client.host`: behind a reverse proxy it is
the real client only when uvicorn's proxy-headers handling is on (the Docker image passes --proxy-headers, which
trusts X-Forwarded-For from FORWARDED_ALLOW_IPS, loopback by default). Nothing here reads that header itself.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import HTTPException, Request

WINDOW = 60.0  # seconds
_SWEEP_EVERY = 60.0  # seconds between passes that drop buckets with no recent hits
_MAX_BUCKETS = 10_000  # hard ceiling on tracked (ip, group) pairs

_hits: dict[tuple[str, str], deque[float]] = {}
_lock = threading.Lock()
_last_sweep = 0.0


def reset() -> None:
    """Forget every bucket (tests)."""
    global _last_sweep
    with _lock:
        _hits.clear()
        _last_sweep = 0.0


def _sweep(now: float) -> None:
    global _last_sweep
    if now - _last_sweep < _SWEEP_EVERY and len(_hits) < _MAX_BUCKETS:
        return
    _last_sweep = now
    for key in [k for k, q in _hits.items() if not q or q[-1] <= now - WINDOW]:
        del _hits[key]
    while len(_hits) >= _MAX_BUCKETS:  # still full of live buckets: drop the least recently used
        del _hits[min(_hits, key=lambda k: _hits[k][-1])]


def check(ip: str, group: str, limit: int, now: float | None = None) -> int:
    """Record a hit; returns 0 when allowed, else the seconds to wait before the next one would be."""
    now = time.monotonic() if now is None else now
    with _lock:
        _sweep(now)
        queue = _hits.setdefault((ip, group), deque())
        while queue and queue[0] <= now - WINDOW:
            queue.popleft()
        if len(queue) >= limit:
            return max(1, math.ceil(queue[0] + WINDOW - now))
        queue.append(now)
        return 0


def limit(group: str, per_minute: int) -> Callable[[Request], None]:
    """A route dependency: answer 429 with Retry-After once a client IP exceeds `per_minute` hits in the group."""

    def dependency(request: Request) -> None:
        ip = request.client.host if request.client else "unknown"
        wait = check(ip, group, per_minute)
        if wait:
            raise HTTPException(429, "Too many requests; try again shortly", headers={"Retry-After": str(wait)})

    return dependency


AUTH = limit("auth", 10)  # the sign-in start and callback routes
STORE_ACTION = limit("store", 10)  # sync start, credential tests, connect/PUT credentials
IGDB = limit("igdb", 60)  # IGDB search and add-game
