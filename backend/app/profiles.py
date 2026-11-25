"""Profiles: who is playing. There is no login; a deployment is private and a profile is just a named
workspace picked at startup (like a streaming service's "Who's watching?").

The browser remembers its choice for the session and sends it in the X-Gamestack-Profile header.
Profiles separate people's boards, libraries and credentials; they are NOT a security boundary,
because anyone who can reach the app can open any profile. Keep the deployment on a private network.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .board import seed_profile_board
from .database import get_db
from .models import (
    Achievement,
    BoardCard,
    BoardColumn,
    DismissedGame,
    GOGLibraryItem,
    IntegrationCredential,
    PlaytimeSnapshot,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
    SteamWishlistItem,
    SyncRun,
)

PROFILE_HEADER = "X-Gamestack-Profile"
MAX_PROFILES = 30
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


def current_profile(db: Session = Depends(get_db), x_gamestack_profile: str | None = Header(default=None)) -> Profile:
    """The profile the browser picked. A missing or stale choice means the picker must be shown again."""
    try:
        profile_id = int(x_gamestack_profile or "")
    except ValueError:
        raise HTTPException(401, "Choose a profile to continue") from None
    profile = db.get(Profile, profile_id)
    if profile is None:
        raise HTTPException(401, "Choose a profile to continue")
    return profile


@router.get("")
def list_profiles(db: Session = Depends(get_db)):
    return {"profiles": [_out(p) for p in db.scalars(select(Profile).order_by(Profile.name_key, Profile.id))]}


@router.post("", status_code=201)
def create_profile(payload: ProfileName, db: Session = Depends(get_db)):
    name, key = _clean(payload.name)
    if (db.scalar(select(func.count(Profile.id))) or 0) >= MAX_PROFILES:
        raise HTTPException(409, f"At most {MAX_PROFILES} profiles are supported")
    profile = Profile(name=name, name_key=key)
    db.add(profile)
    try:
        db.flush()
        seed_profile_board(db, profile.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A profile with that name already exists") from None
    return _out(profile)


@router.patch("/{profile_id}")
def rename_profile(profile_id: int, payload: ProfileName, db: Session = Depends(get_db)):
    profile = db.get(Profile, profile_id)
    if not profile:
        raise HTTPException(404, "Profile not found")
    profile.name, profile.name_key = _clean(payload.name)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A profile with that name already exists") from None
    return _out(profile)


@router.delete("/{profile_id}", status_code=204)
def delete_profile(profile_id: int, db: Session = Depends(get_db)):
    """Delete a profile and everything it owns. Cards go before columns (columns are RESTRICTed)."""
    profile = db.get(Profile, profile_id)
    if not profile:
        raise HTTPException(404, "Profile not found")
    for model in (
        Achievement,
        PlaytimeSnapshot,
        BoardCard,
        DismissedGame,
        BoardColumn,
        SteamLibraryItem,
        SteamWishlistItem,
        PSNLibraryItem,
        GOGLibraryItem,
        SyncRun,
        IntegrationCredential,
    ):
        db.execute(delete(model).where(model.profile_id == profile_id))
    db.delete(profile)
    db.commit()
