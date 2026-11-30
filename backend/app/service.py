"""Server-wide services (IGDB, the Steam key, the Xbox Azure app): set in the environment, shared by every user."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from . import igdb, xbox
from .auth import is_admin
from .config import get_settings
from .models import Profile, User

IGDB_FOR_ADMIN = "Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env"
IGDB_FOR_USER = "Game search is not set up on this server yet"
STEAM_FOR_ADMIN = "Set STEAM_API_KEY in .env"
STEAM_FOR_USER = "Steam sync is not set up on this server yet"
XBOX_FOR_ADMIN = "Set XBOX_CLIENT_ID and XBOX_CLIENT_SECRET in .env"
XBOX_FOR_USER = "Xbox is not set up on this server yet"


def _sees_setup_steps(db: Session, profile: Profile) -> bool:
    """Who owns the server: with sign-in off, whoever uses it; otherwise a user listed in GAMESTACK_ADMINS."""
    if get_settings().gamestack_auth == "none":
        return True
    return is_admin(db, db.get(User, profile.user_id) if profile.user_id is not None else None)


def igdb_unavailable_message(db: Session, profile: Profile) -> str | None:
    if igdb.is_configured():
        return None
    return IGDB_FOR_ADMIN if _sees_setup_steps(db, profile) else IGDB_FOR_USER


def service_status(db: Session, profile: Profile) -> dict[str, dict[str, Any]]:
    steam_set = bool(get_settings().steam_api_key)
    steam_message = None if steam_set else STEAM_FOR_ADMIN if _sees_setup_steps(db, profile) else STEAM_FOR_USER
    xbox_message = None if xbox.is_configured() else XBOX_FOR_ADMIN if _sees_setup_steps(db, profile) else XBOX_FOR_USER
    igdb_message = igdb_unavailable_message(db, profile)
    return {
        "igdb": {"configured": igdb_message is None, "message": igdb_message},
        "steam": {"configured": steam_set, "message": steam_message},
        "xbox": {"configured": xbox_message is None, "message": xbox_message},
    }
