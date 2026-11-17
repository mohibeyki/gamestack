"""Identity for a deployment that deliberately has no login of its own.

Backlogg never authenticates anybody. In multi-user mode (USER_HEADER set) it trusts the identity
header added by the reverse proxy / SSO gateway in front of it, and keeps each identity's board,
Steam library, sync history and credentials separate. Without USER_HEADER there is exactly one user.
"""

from __future__ import annotations

import hmac
import re

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .board import seed_user_board
from .config import get_settings
from .database import get_db
from .models import User

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _identity(request: Request) -> str:
    settings = get_settings()
    if not settings.multi_user:
        return settings.default_user.strip().casefold() or "local"
    if settings.trusted_proxy_secret:
        supplied = request.headers.get(settings.proxy_secret_header, "")
        if not hmac.compare_digest(supplied.encode(), settings.trusted_proxy_secret.encode()):
            # Do not say which part failed; this means the request did not come through the proxy.
            raise HTTPException(403, "Forbidden")
    raw = request.headers.get(settings.user_header, "").strip()
    if not raw:
        raise HTTPException(401, f"Missing identity header {settings.user_header}")
    if len(raw) > 255 or _CONTROL.search(raw):
        raise HTTPException(400, "Invalid identity header")
    identity = raw.casefold()
    allowed = settings.allowed_user_set
    if allowed and identity not in allowed:
        raise HTTPException(403, "This identity is not allowed to use Backlogg")
    return identity


def get_or_create_user(db: Session, external_id: str) -> User:
    user = db.scalar(select(User).where(User.external_id == external_id))
    if user:
        return user
    user = User(external_id=external_id)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        # Two first requests from the same new user raced; the other one won.
        db.rollback()
        return db.scalars(select(User).where(User.external_id == external_id)).one()
    seed_user_board(db, user.id)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return db.scalars(select(User).where(User.external_id == external_id)).one()
    return user


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    return get_or_create_user(db, _identity(request))
