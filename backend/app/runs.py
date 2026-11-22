"""Sync run bookkeeping shared by the Steam, PlayStation and GOG syncs."""

from __future__ import annotations

import time
from collections.abc import Callable

from sqlalchemy import update
from sqlalchemy.orm import Session

from .models import SyncRun, utcnow

HEARTBEAT_EVERY = 15  # seconds between database writes from a busy loop


def claim_run(db: Session, run_id: int) -> SyncRun | None:
    """Atomically move a queued run to running; None when it is gone or no longer queued.

    A run that was marked stale and failed (or is already running elsewhere) must not start again.
    """
    now = utcnow()
    claimed = db.execute(
        update(SyncRun)
        .where(SyncRun.id == run_id, SyncRun.status == "queued")
        .values(status="running", started_at=now, heartbeat_at=now)
    )
    db.commit()
    if claimed.rowcount != 1:
        return None
    return db.get(SyncRun, run_id, populate_existing=True)


def heartbeat(db: Session, run_id: int) -> Callable[[], None]:
    """A function to call from long loops; it records progress at most every HEARTBEAT_EVERY seconds."""
    last = time.monotonic()

    def beat() -> None:
        nonlocal last
        if time.monotonic() - last < HEARTBEAT_EVERY:
            return
        last = time.monotonic()
        db.execute(
            update(SyncRun).where(SyncRun.id == run_id, SyncRun.status == "running").values(heartbeat_at=utcnow())
        )
        db.commit()

    return beat
