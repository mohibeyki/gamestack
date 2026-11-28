"""Profiles: named workspaces (board, libraries, credentials) owned by a signed-in user.

The browser remembers its choice and sends it in the X-Gamestack-Profile header. With sign-in on, a
profile is only usable by its owner: someone else's profile answers 404, exactly like one that does not exist,
and the profile routes only ever list and change the caller's own. With GAMESTACK_AUTH=none (loopback
development) every profile is open.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import optional_user, require_user
from .board import seed_profile_board
from .config import get_settings
from .database import get_db
from .models import (
    Achievement,
    BoardCard,
    BoardColumn,
    DismissedGame,
    IntegrationCredential,
    PlaytimeSnapshot,
    Profile,
    SteamWishlistItem,
    SyncRun,
    User,
)
from .stores import STORES

PROFILE_HEADER = "X-Gamestack-Profile"
MAX_NAME = 40
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])


class ProfileName(BaseModel):
    name: str = Field(min_length=1, max_length=40)


def _clean(name: str) -> tuple[str, str]:
    cleaned = " ".join(name.split())
    if not cleaned or _CONTROL.search(cleaned):
        raise HTTPException(400, "Enter a profile name")
    return cleaned, cleaned.casefold()


def _out(profile: Profile) -> dict:
    return {"id": profile.id, "name": profile.name}


def current_profile(
    db: Session = Depends(get_db),
    user: User | None = Depends(optional_user),
    x_gamestack_profile: str | None = Header(default=None),
) -> Profile:
    """The profile the browser picked, if the signed-in user owns it. A missing or stale choice means the picker
    must be shown again."""
    try:
        profile_id = int(x_gamestack_profile or "")
    except ValueError:
        raise HTTPException(401, "Choose a profile to continue") from None
    profile = db.get(Profile, profile_id)
    if get_settings().gamestack_auth == "none":
        if profile is None:
            raise HTTPException(401, "Choose a profile to continue")
        return profile
    if user is None:
        raise HTTPException(401, "Sign in required", headers={"X-Gamestack-Auth": "required"})
    if profile is None or profile.user_id != user.id:
        raise HTTPException(404, "Profile not found")
    return profile


def _owned(user: User | None):
    """The condition for "the caller's profiles": all of them in `none` mode."""
    return Profile.user_id == user.id if user is not None else true()


def _name_taken(db: Session, user: User | None, key: str, except_id: int | None = None) -> bool:
    """Names are unique per owner. The database enforces it for users; unowned profiles are checked here."""
    stmt = select(Profile.id).where(Profile.name_key == key, Profile.user_id == (user.id if user else None))
    if except_id is not None:
        stmt = stmt.where(Profile.id != except_id)
    return db.scalar(stmt) is not None


def _create(db: Session, user: User | None, name: str) -> Profile:
    name, key = _clean(name)
    limit = get_settings().gamestack_max_profiles
    if user is not None and (db.scalar(select(func.count(Profile.id)).where(Profile.user_id == user.id)) or 0) >= limit:
        raise HTTPException(409, f"At most {limit} profiles per account are supported")
    if _name_taken(db, user, key):
        raise HTTPException(409, "A profile with that name already exists")
    profile = Profile(name=name, name_key=key, user_id=user.id if user else None)
    db.add(profile)
    try:
        db.flush()
        seed_profile_board(db, profile.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A profile with that name already exists") from None
    return profile


def ensure_default_profile(db: Session, user: User) -> None:
    """A user who signs in with no profile gets one, named after their display name."""
    if db.scalar(select(Profile.id).where(Profile.user_id == user.id).limit(1)) is not None:
        return
    try:
        _clean(user.display_name)
        name = user.display_name
    except HTTPException:
        name = "Me"
    _create(db, user, name[:40])


def _own_or_404(db: Session, user: User | None, profile_id: int) -> Profile:
    profile = db.scalar(select(Profile).where(Profile.id == profile_id, _owned(user)))
    if profile is None:
        raise HTTPException(404, "Profile not found")
    return profile


@router.get("")
def list_profiles(db: Session = Depends(get_db), user: User | None = Depends(require_user)):
    stmt = select(Profile).where(_owned(user)).order_by(Profile.name_key, Profile.id)
    return {"profiles": [_out(p) for p in db.scalars(stmt)]}


@router.post("", status_code=201)
def create_profile(payload: ProfileName, db: Session = Depends(get_db), user: User | None = Depends(require_user)):
    return _out(_create(db, user, payload.name))


@router.patch("/{profile_id}")
def rename_profile(
    profile_id: int, payload: ProfileName, db: Session = Depends(get_db), user: User | None = Depends(require_user)
):
    profile = _own_or_404(db, user, profile_id)
    name, key = _clean(payload.name)
    if _name_taken(db, user, key, except_id=profile.id):
        raise HTTPException(409, "A profile with that name already exists")
    profile.name, profile.name_key = name, key
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A profile with that name already exists") from None
    return _out(profile)


@router.delete("/{profile_id}", status_code=204)
def delete_profile(profile_id: int, db: Session = Depends(get_db), user: User | None = Depends(require_user)):
    """Delete one of the caller's profiles and everything it owns. Cards go before columns (columns are RESTRICTed).
    The picker copes with having none (it offers to create one), so the last profile may go too."""
    profile = _own_or_404(db, user, profile_id)
    delete_profile_data(db, profile)
    db.commit()


def delete_profile_data(db: Session, profile: Profile) -> None:
    """Remove a profile and everything it owns (no commit). Cards go before columns (columns are RESTRICTed)."""
    for model in (
        Achievement,
        PlaytimeSnapshot,
        BoardCard,
        DismissedGame,
        BoardColumn,
        SteamWishlistItem,
        *(store.model for store in STORES),
        SyncRun,
        IntegrationCredential,
    ):
        db.execute(delete(model).where(model.profile_id == profile.id))
    db.delete(profile)
