import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from . import ephemeral, runs
from .config import get_settings
from .models import AuthSession, IGDBQueryCache, utcnow
from .util import format_exception_scrubbed

logger = logging.getLogger(__name__)

HOUSEKEEPING_EVERY = 3600  # seconds; how often one process cleans up
_next_run = 0.0
_lock = threading.Lock()


def _due() -> bool:
    global _next_run
    now = time.monotonic()
    with _lock:
        if _next_run > now:
            return False
        _next_run = now + HOUSEKEEPING_EVERY
        return True


def delete_expired(db: Session) -> None:
    now = utcnow()
    cache_cutoff = now - timedelta(hours=get_settings().igdb_cache_ttl_hours)
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
    db.execute(delete(IGDBQueryCache).where(IGDBQueryCache.fetched_at < cache_cutoff))
    db.commit()


def run(db: Session) -> None:
    """Remove expired rows and fail stale sync runs. No cron job: runs on sign-in or an idle sync step.
    Cheap, throttled, and it never raises."""
    if not _due():
        return
    try:
        ephemeral.purge()
        runs.fail_stale_runs(db)
        delete_expired(db)
    except Exception:
        db.rollback()
        logger.error("Housekeeping failed\n%s", format_exception_scrubbed())
