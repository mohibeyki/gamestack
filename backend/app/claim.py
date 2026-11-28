"""Give an unowned profile (a library made before accounts existed) to an account:

    python -m app.claim discord:<id> | steam:<id> [--profile ID]      (just claim ...; a bare number means Discord)

Nobody can open an unowned profile while sign-in is on. With exactly one, --profile is optional; with several, the
command lists them and asks for --profile. The account is created if no account has that identity yet (its name is
filled in at the first sign-in). If the account already has a library with games, nothing happens; if it only has the
empty one made when it signed in, that one is deleted and the claimed profile takes its place.
It never makes the account an admin; that is what GAMESTACK_ADMINS is for.
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .auth import Identity, add_account, delete_profile, find_account, parse_account_ref
from .models import BoardCard, Profile, User, utcnow
from .stores import STORES


class ClaimError(Exception):
    """Nothing was changed; the message says why."""


def _games(db: Session, profile: Profile) -> int:
    return db.scalar(select(func.count(BoardCard.id)).where(BoardCard.profile_id == profile.id)) or 0


def _has_games(db: Session, profile: Profile) -> bool:
    """Cards or store items: more than the columns and the Steam id a new account starts with."""
    return _games(db, profile) > 0 or any(
        db.scalar(select(store.model).where(store.model.profile_id == profile.id).limit(1)) for store in STORES
    )


def _describe(db: Session, profile: Profile) -> str:
    last = db.scalar(select(func.max(BoardCard.updated_at)).where(BoardCard.profile_id == profile.id))
    return f"  id {profile.id}: {_games(db, profile)} games, last activity {(last or profile.created_at):%Y-%m-%d}"


def claim(db: Session, account_ref: str, profile_id: int | None = None) -> tuple[User, Profile]:
    provider, external_id = parse_account_ref(account_ref, bare_is_discord=True)
    unowned = list(db.scalars(select(Profile).where(Profile.user_id.is_(None)).order_by(Profile.id)))
    if profile_id is not None:
        chosen = next((p for p in unowned if p.id == profile_id), None)
        if chosen is None:
            raise ClaimError(f"Profile {profile_id} does not exist or already belongs to an account")
    elif not unowned:
        raise ClaimError("There is no unowned profile to claim")
    elif len(unowned) == 1:
        chosen = unowned[0]
    else:
        lines = "\n".join(_describe(db, p) for p in unowned)
        raise ClaimError(f"There are {len(unowned)} unowned profiles; pass --profile ID for one of them:\n{lines}")

    account = find_account(db, provider, external_id)
    user = db.get(User, account.user_id) if account else None
    if user is not None:
        current = db.scalar(select(Profile).where(Profile.user_id == user.id))
        if current is not None:
            if _has_games(db, current):
                raise ClaimError(f"{user.display_name} already has a library with games (profile {current.id})")
            delete_profile(db, current)
            db.flush()
    else:
        user = User(display_name=external_id, created_at=utcnow())
        db.add(user)
        db.flush()
        add_account(db, user.id, Identity(provider, external_id, external_id, None))
    chosen.user_id = user.id
    db.commit()
    return user, chosen


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.claim", description=__doc__.split("\n")[0])
    parser.add_argument("account", help="discord:<id> or steam:<17-digit id>")
    parser.add_argument("--profile", type=int, help="the unowned profile to claim (needed when there are several)")
    args = parser.parse_args(argv)
    from .database import SessionLocal

    try:
        with SessionLocal() as db:
            _, profile = claim(db, args.account, args.profile)
    except (ClaimError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Profile {profile.id} now belongs to {args.account}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
