"""Give every profile that has no owner to one Discord account: python -m app.claim_profiles <discord_id>

Profiles made before accounts existed have no owner, and nobody can open them while sign-in is on. Run this once
after upgrading (`just claim-profiles <discord_id>`). The account row is created if it does not exist yet (its name is
filled in at the first sign-in). If a claimed profile has the name of one the account already has, it becomes
"Name (2)" and so on.
"""

from __future__ import annotations

import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Profile, User, utcnow
from .profiles import MAX_NAME


def claim_profiles(db: Session, discord_id: str) -> tuple[User, list[Profile]]:
    discord_id = discord_id.strip()
    if not discord_id.isdigit():
        raise ValueError(
            "A Discord user id is a number (enable Developer Mode, then right-click yourself > Copy User ID)"
        )
    user = db.scalar(select(User).where(User.discord_id == discord_id))
    if user is None:
        user = User(discord_id=discord_id, username=discord_id, created_at=utcnow())
        db.add(user)
        db.flush()
    taken = set(db.scalars(select(Profile.name_key).where(Profile.user_id == user.id)))
    claimed = []
    for profile in db.scalars(select(Profile).where(Profile.user_id.is_(None)).order_by(Profile.id)):
        name, key, n = profile.name, profile.name_key, 1
        while key in taken:
            n += 1
            suffix = f" ({n})"
            name = f"{profile.name[: MAX_NAME - len(suffix)]}{suffix}"
            key = name.casefold()
        taken.add(key)
        profile.name, profile.name_key, profile.user_id = name, key, user.id
        claimed.append(profile)
    db.commit()
    return user, claimed


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m app.claim_profiles <discord_id>", file=sys.stderr)
        return 2
    from .config import get_settings
    from .database import SessionLocal

    try:
        with SessionLocal() as db:
            _, claimed = claim_profiles(db, argv[0])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"Assigned {len(claimed)} unowned profile(s) to Discord user {argv[0].strip()}"
        + (": " + ", ".join(p.name for p in claimed) if claimed else "")
    )
    if argv[0].strip() not in {i.strip() for i in get_settings().gamestack_discord_allowed_ids.split(",")}:
        print("Note: that id is not in GAMESTACK_DISCORD_ALLOWED_IDS, so it cannot sign in yet.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
