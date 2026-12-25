from __future__ import annotations

import hashlib
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import OAuthGrant, OAuthToken, aware, utcnow

READ_SCOPE = "gamestack:read"
WRITE_SCOPE = "gamestack:write"
SCOPES = (READ_SCOPE, WRITE_SCOPE)
ACCESS_KIND = "access"
REFRESH_KIND = "refresh"
GRANT_TOUCH = timedelta(minutes=5)
DEV_ORIGIN = "http://localhost:8000"
RESOURCE_PATH = "/mcp"
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"


def issuer_url(settings: Settings) -> str:
    return settings.gamestack_public_origin.rstrip("/") or DEV_ORIGIN


def resource_url(settings: Settings) -> str:
    return issuer_url(settings) + RESOURCE_PATH


def resource_metadata_url(settings: Settings) -> str:
    return issuer_url(settings) + RESOURCE_METADATA_PATH + RESOURCE_PATH


def can_write(grant: OAuthGrant) -> bool:
    return WRITE_SCOPE in grant.scopes.split()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _find_token(db: Session, token: str, kind: str | None = None) -> OAuthToken | None:
    query = select(OAuthToken).where(OAuthToken.token_hash == _hash(token), OAuthToken.expires_at > utcnow())
    if kind:
        query = query.where(OAuthToken.kind == kind)
    return db.scalar(query)


def grant_for_access_token(db: Session, token: str) -> OAuthGrant | None:
    stored = _find_token(db, token, ACCESS_KIND)
    grant = db.get(OAuthGrant, stored.grant_id) if stored else None
    if grant is None:
        return None
    now = utcnow()
    if grant.last_used_at is None or now - aware(grant.last_used_at) >= GRANT_TOUCH:
        grant.last_used_at = now
        db.commit()
    db.expunge(grant)
    grant.scopes = stored.scopes
    return grant
