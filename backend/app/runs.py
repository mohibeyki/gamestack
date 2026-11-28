"""Sync run bookkeeping shared by the Steam, PlayStation and GOG syncs."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session

from . import igdb
from .achievements import delete_item
from .models import SyncRun, utcnow
from .util import format_exception_scrubbed, scrub_secrets

logger = logging.getLogger(__name__)

TTB_BACKFILL_LIMIT = 500  # games per sync; IGDB answers 200 per request

def claim_run(db: Session, run_id: int) -> SyncRun | None:
    """Atomically move a queued run to running; None when it is gone or no longer queued.

    A run that already failed (the server restarted) or is already running must not start again.
    """
    now = utcnow()
    claimed = db.execute(
        update(SyncRun)
        .where(SyncRun.id == run_id, SyncRun.status == "queued")
        .values(status="running", started_at=now)
    )
    db.commit()
    if claimed.rowcount != 1:
        return None
    return db.get(SyncRun, run_id, populate_existing=True)


def run_job(
    db: Session,
    run_id: int,
    user_errors: tuple[type[Exception], ...],
    defaults: dict[str, int],
    work: Callable[[int, dict[str, Any], list[dict[str, str]]], dict[str, Any]],
) -> None:
    """Run one queued sync and record how it ended.

    `work(profile_id, counts, skipped)` does the sync, fills `counts` (starting from `defaults`) and `skipped`,
    and returns extra summary figures. An exception of a type in `user_errors` shows its message on the failed run;
    any other one only says to check the server logs.
    """
    run = claim_run(db, run_id)
    if not run:
        return
    platform, profile_id = run.platform, run.profile_id
    counts: dict[str, Any] = dict(defaults)
    skipped: list[dict[str, str]] = []
    try:
        extra = work(profile_id, counts, skipped)
        _backfill_time_to_beat(db, profile_id, counts)
        run = db.get(SyncRun, run_id)
        run.status = "completed"
        run.summary = {**counts, **extra, "skipped_sources": skipped}
        run.finished_at = utcnow()
        db.commit()
    except Exception as exc:
        # An httpx error can carry the request URL, and the Steam key is in its query string.
        logger.error("%s sync run %s failed\n%s", platform, run_id, format_exception_scrubbed())
        db.rollback()
        run = db.get(SyncRun, run_id)
        if run:
            run.status = "failed"
            run.error_message = (
                scrub_secrets(str(exc))
                if isinstance(exc, user_errors)
                else "Sync failed unexpectedly; check server logs."
            )
            run.summary = {**counts, "skipped_sources": skipped}
            run.finished_at = utcnow()
            db.commit()


def _backfill_time_to_beat(db: Session, profile_id: int, counts: dict[str, Any]) -> None:
    """After a successful sync, look up the time to beat of the profile's due games. IGDB errors are only counted."""
    try:
        igdb.backfill_time_to_beat(db, profile_id, TTB_BACKFILL_LIMIT)
    except Exception as exc:
        db.rollback()
        counts["time_to_beat_errors"] = counts.get("time_to_beat_errors", 0) + 1
        logger.warning("Time-to-beat backfill after the sync of profile %s skipped: %s", profile_id, exc)


def unmatched_games(model: Any) -> Any:
    """SQL filter for store items that are games or DLC without an IGDB match (the ones listed as unmatched)."""
    return and_(model.igdb_id.is_(None), model.app_type.in_(["game", "dlc"]))


def count_rows(db: Session, model: Any, profile_id: int, *where: Any) -> int:
    return db.scalar(select(func.count()).select_from(model).where(model.profile_id == profile_id, *where)) or 0


def remove_absent(
    db: Session, profile_id: int, store: str, key: str, rows: Iterable[Any], gone: Callable[[Any], bool]
) -> int:
    """Delete the stored items (and their achievements) for which `gone(row)` is true; returns how many.
    A matched IGDB game and its card always survive."""
    removed = 0
    for row in rows:
        if gone(row):
            delete_item(db, profile_id, store, getattr(row, key))
            db.delete(row)
            removed += 1
    db.commit()
    return removed
