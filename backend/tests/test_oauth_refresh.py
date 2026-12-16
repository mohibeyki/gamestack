"""A token another request already refreshed is reused, not refreshed again over it."""

from datetime import timedelta

from app.integrations import save_credentials
from app.models import Profile, utcnow
from app.oauth import access_token


class Rejected(Exception):
    pass


def tokens(name, minutes):
    return {"access_token": name, "access_expires_at": (utcnow() + timedelta(minutes=minutes)).isoformat()}


def test_a_token_refreshed_by_another_request_is_used(factory):
    with factory() as db:
        profile = Profile()
        db.add(profile)
        db.flush()
        stale = {**tokens("old", -5), "refresh_token": "r"}
        save_credentials(db, profile.id, "psn", {**stale, **tokens("fresh", 30)})

        def refresh(creds):
            raise AssertionError("refreshed again")

        assert access_token(db, profile.id, "psn", stale, refresh, Rejected) == "fresh"
