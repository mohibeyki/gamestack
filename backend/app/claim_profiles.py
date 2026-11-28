"""Give every profile that has no owner to one account: python -m app.claim_profiles discord:<id> | steam:<id>

Profiles made before accounts existed have no owner, and nobody can open them while sign-in is on. Run this once
after upgrading (`just claim-profiles discord:<id>`; a bare number means a Discord id). The account is created if no
account has that identity yet (its name is filled in at the first sign-in, and it is the admin if there is none).
If a claimed profile has the name of one the account already has, it becomes "Name (2)" and so on.
"""

from __future__ import annotations

import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import Identity, add_account, find_account, parse_account_ref
from .models import Profile, User, utcnow
from .profiles import MAX_NAME


def claim_profiles(db: Session, account_ref: str) -> tuple[User, list[Profile]]:
    provider, external_id = parse_account_ref(account_ref, bare_is_discord=True)
    account = find_account(db, provider, external_id)
    if account is not None:
        user = db.get(User, account.user_id)
    else:
        has_admin = db.scalar(select(User.id).where(User.is_admin.is_(True)).limit(1)) is not None
        user = User(display_name=external_id, created_at=utcnow(), is_admin=not has_admin)
        db.add(user)
        db.flush()
        add_account(db, user.id, Identity(provider, external_id, external_id, None))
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
        print("usage: python -m app.claim_profiles discord:<id> | steam:<id>", file=sys.stderr)
        return 2
    from .database import SessionLocal

    try:
        with SessionLocal() as db:
            _, claimed = claim_profiles(db, argv[0])
        provider, external_id = parse_account_ref(argv[0], bare_is_discord=True)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"Assigned {len(claimed)} unowned profile(s) to {provider.title()} account {external_id}"
        + (": " + ", ".join(p.name for p in claimed) if claimed else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
