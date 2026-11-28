"""Admin-only: invite links and deleting accounts."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import invites
from .auth import linked_providers, require_admin
from .config import get_settings
from .database import get_db
from .models import AuthSession, DiscordAccount, Invite, Profile, SteamAccount, User, iso_utc, utcnow
from .profiles import delete_profile_data

router = APIRouter(prefix="/api/admin", tags=["admin"])


class NewInvite(BaseModel):
    days: int = Field(invites.DEFAULT_DAYS, ge=1, le=invites.MAX_DAYS)


def _invite_out(invite: Invite, names: dict[int, str]) -> dict:
    return {
        "id": invite.id,
        "status": invites.status(invite, utcnow()),
        "created_by": names.get(invite.created_by),
        "created_at": iso_utc(invite.created_at),
        "expires_at": iso_utc(invite.expires_at),
        "used_by": names.get(invite.used_by),
        "used_at": iso_utc(invite.used_at),
    }


def _names(db: Session) -> dict[int, str]:
    return {uid: name for uid, name in db.execute(select(User.id, User.display_name))}


@router.post("/invites", status_code=201)
def create_invite(payload: NewInvite, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The only answer that ever contains the token (and so the link); only its hash is stored."""
    open_count = db.scalar(select(func.count(Invite.id)).where(Invite.used_at.is_(None), Invite.expires_at > utcnow()))
    if (open_count or 0) >= invites.MAX_OPEN:
        raise HTTPException(409, f"At most {invites.MAX_OPEN} unused invites at a time; revoke some first")
    invite, token = invites.create(db, admin.id, payload.days)
    origin = get_settings().gamestack_public_origin.rstrip("/")
    return {**_invite_out(invite, _names(db)), "token": token, "url": f"{origin}/invite/{token}"}


@router.get("/invites")
def list_invites(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    names = _names(db)
    rows = db.scalars(select(Invite).order_by(Invite.id.desc()).limit(200))
    return {"invites": [_invite_out(row, names) for row in rows]}


@router.delete("/invites/{invite_id}", status_code=204)
def revoke_invite(invite_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Revoking deletes the invite, so its link stops working (a used one just leaves the list)."""
    invite = db.get(Invite, invite_id)
    if invite is None:
        raise HTTPException(404, "Invite not found")
    db.delete(invite)
    db.commit()


@router.get("/users")
def list_users(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return {
        "users": [
            {
                "id": user.id,
                "display_name": user.display_name,
                "is_admin": bool(user.is_admin),
                "created_at": iso_utc(user.created_at),
                "last_login_at": iso_utc(user.last_login_at),
                "providers": [name for name, linked in linked_providers(db, user).items() if linked],
            }
            for user in db.scalars(select(User).order_by(User.id))
        ]
    }


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Delete an account with its sessions, linked sign-in methods and profiles (and everything in them). The only
    way to cut someone off, since an existing account signs in whatever the allowlist says. Admins cannot delete
    themselves, so there is always one."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    if user.id == admin.id:
        raise HTTPException(409, "You cannot delete your own account")
    for profile in db.scalars(select(Profile).where(Profile.user_id == user.id)).all():
        delete_profile_data(db, profile)
    for model in (AuthSession, DiscordAccount, SteamAccount):
        db.execute(delete(model).where(model.user_id == user.id))
    db.delete(user)
    db.commit()
