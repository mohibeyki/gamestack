from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from .integrations import locked_credentials, save_credentials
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
    due: Callable[[dict[str, Any]], bool] = lambda creds: False,
) -> str:
    if (token := unexpired_token(creds)) and not due(creds):
        return token
    creds = locked_credentials(db, profile_id, platform)
    if (token := unexpired_token(creds)) and not due(creds):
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


def unexpired_token(creds: dict[str, Any]) -> str | None:
    expires = parse_time(creds.get("access_expires_at"))
    if creds.get("access_token") and expires and expires - REFRESH_MARGIN > utcnow():
        return creds["access_token"]
    return None


def refresh_name(
    db: Session, profile_id: int, platform: str, key: str, token: str, fetch: Callable[[str], str | None]
) -> str | None:
    fetched = fetch(token)
    creds = locked_credentials(db, profile_id, platform)
    name = fetched or creds.get(key)
    if creds and name != creds.get(key):
        save_credentials(db, profile_id, platform, {**creds, key: name})
    else:
        db.commit()
    return name
