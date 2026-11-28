import logging

import httpx
import pytest
from sqlalchemy import select

from app import steam
from app.models import Profile, SyncRun
from app.util import scrub_secrets

KEY = "SECRETSTEAMKEY0123456789ABCDEF"
URL = f"https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/?key={KEY}&steamid=7656119800000000"


def _run_steam_sync(factory, monkeypatch, failure):
    monkeypatch.setattr(steam, "credentials_for", lambda *_: {"api_key": KEY, "steam_id": "76561198000000000"})

    def failing_get(url, params=None, **_):
        raise failure

    monkeypatch.setattr(steam.httpx, "get", failing_get)
    with factory() as db:
        profile = Profile(name="Me", name_key="me")
        db.add(profile)
        db.flush()
        run = SyncRun(profile_id=profile.id, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        steam.run_sync(db, run.id)
        db.expire_all()
        return db.scalar(select(SyncRun))


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError(f"All connection attempts failed for {URL}"),  # a transport error that names the URL
        RuntimeError(f"unexpected failure fetching {URL}"),  # an unplanned error: only its traceback is logged
    ],
)
def test_steam_key_stays_out_of_logs_and_stored_errors(factory, monkeypatch, caplog, failure):
    if isinstance(failure, RuntimeError):
        monkeypatch.setattr(steam, "_steam_get", lambda *a, **k: (_ for _ in ()).throw(failure))
    with caplog.at_level(logging.DEBUG):
        run = _run_steam_sync(factory, monkeypatch, failure)
    assert run.status == "failed"
    assert KEY not in (run.error_message or "")
    assert KEY not in caplog.text
    assert "sync run" in caplog.text and "key=<redacted>" in caplog.text  # the URL was in the traceback, scrubbed


def test_scrub_secrets():
    assert scrub_secrets(f"GET {URL} failed") == (
        "GET https://api.steampowered.com/IPlayerService/GetOwnedGames/v0001/?key=<redacted>&steamid=7656119800000000 failed"
    )
    assert scrub_secrets("x?steamid=1&key=abc") == "x?steamid=1&key=<redacted>"
    assert scrub_secrets("nothing to hide, monkey=1") == "nothing to hide, monkey=1"
