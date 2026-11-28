"""Invite links: a random token (only its SHA-256 is stored) that lets one new person create an account, once."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import Invite, aware, utcnow

DEFAULT_DAYS = 7
MAX_DAYS = 30
MAX_OPEN = 50  # unused, unexpired invites at one time


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(db: Session, created_by: int, days: int = DEFAULT_DAYS) -> tuple[Invite, str]:
    token = secrets.token_urlsafe(24)
    now = utcnow()
    invite = Invite(
        token_hash=_hash(token), created_by=created_by, created_at=now, expires_at=now + timedelta(days=days)
    )
    db.add(invite)
    db.commit()
    return invite, token


def find_valid(db: Session, token: str) -> Invite | None:
    """The unused, unexpired invite for this token, if any."""
    if not token or len(token) > 100:
        return None
    return db.scalar(
        select(Invite).where(Invite.token_hash == _hash(token), Invite.used_at.is_(None), Invite.expires_at > utcnow())
    )


def consume(db: Session, invite: Invite, user_id: int) -> bool:
    """Mark the invite used by this user. False if somebody else used (or revoked) it first; nothing is committed."""
    now = utcnow()
    result = db.execute(
        update(Invite)
        .where(Invite.id == invite.id, Invite.used_at.is_(None), Invite.expires_at > now)
        .values(used_by=user_id, used_at=now)
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def status(invite: Invite, now: datetime) -> str:
    if invite.used_at is not None:
        return "used"
    return "expired" if aware(invite.expires_at) <= now else "pending"
