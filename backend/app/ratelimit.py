from __future__ import annotations

import math
import time
from collections.abc import Callable

from fastapi import HTTPException, Request

from . import ephemeral
from .config import get_settings

WINDOW = 60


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
    now = time.time() if now is None else now
    window = int(now // WINDOW)
    hits = ephemeral.incr(f"rl:{group}:{ip}:{window}", 2 * WINDOW)
    if hits <= limit:
        return 0
    return max(1, math.ceil((window + 1) * WINDOW - now))


def limit(group: str, per_minute: int) -> Callable[[Request], None]:

    def dependency(request: Request) -> None:
        wait = check(client_ip(request), group, per_minute)
        if wait:
            raise HTTPException(429, "Too many requests; try again shortly", headers={"Retry-After": str(wait)})

    return dependency


AUTH = limit("auth", 10)
STORE_ACTION = limit("store", 10)
IGDB = limit("igdb", 60)
