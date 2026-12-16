"""Token handling shared by the PlayStation and GOG sign-ins (each keeps its own requests and payload)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from .integrations import credentials_for, locked_credentials, save_credentials
from .models import utcnow
from .util import parse_time

REFRESH_MARGIN = timedelta(seconds=60)


def access_token(
    db: Session,
    profile_id: int,
    platform: str,
    creds: dict[str, Any],
    refresh: Callable[[dict[str, Any]], dict[str, Any]],
    auth_error: type[Exception],
) -> str:
    """A valid access token: the stored one, or a refreshed one (saved on top of the other stored values).

    `refresh(creds)` asks the store for new tokens and returns them as the values to store. When it raises
    `auth_error` the store rejected the sign-in itself: that is remembered (the UI asks to reconnect and the
    automatic sync stops trying). The stored row is locked while it is refreshed, and a token another request
    refreshed in the meantime is used as it is."""
    if token := _unexpired_token(creds):
        return token
    creds = locked_credentials(db, profile_id, platform)
    if token := _unexpired_token(creds):
        return token
    try:
        payload = refresh(creds)
    except auth_error:
        save_credentials(db, profile_id, platform, {**creds, "needs_reconnect": True})
        raise
    except Exception:
        db.rollback()
        raise
    save_credentials(db, profile_id, platform, {**creds, **payload})
    return payload["access_token"]


def _unexpired_token(creds: dict[str, Any]) -> str | None:
    expires = parse_time(creds.get("access_expires_at"))
    if creds.get("access_token") and expires and expires - REFRESH_MARGIN > utcnow():
        return creds["access_token"]
    return None


def refresh_name(
    db: Session, profile_id: int, platform: str, key: str, token: str, fetch: Callable[[str], str | None]
) -> str | None:
    """The account's display name from `fetch(token)` (else the stored one); the stored value follows it."""
    creds = credentials_for(db, profile_id, platform)
    name = fetch(token) or creds.get(key)
    if name != creds.get(key):
        save_credentials(db, profile_id, platform, {**creds, key: name})
    return name
