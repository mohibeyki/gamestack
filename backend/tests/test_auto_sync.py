from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main
from app.board import create_profile
from app.config import get_settings
from app.database import get_db
from app.integrations import save_credentials
from app.models import Profile, SyncRun, utcnow


@pytest.fixture
def started(factory):
    """The ids of the queued sync runs (nothing runs them: the web page drives them through /sync/step)."""

    def queued_ids() -> list[int]:
        with factory() as db:
            return list(db.scalars(select(SyncRun.id).where(SyncRun.status == "queued").order_by(SyncRun.id)))

    return queued_ids


@pytest.fixture
def client(factory, monkeypatch, started):
    monkeypatch.setenv("AUTO_SYNC_HOURS", "24")
    monkeypatch.setenv("IGDB_CLIENT_ID", "id")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "secret")
    monkeypatch.setenv("STEAM_API_KEY", "key")
    get_settings.cache_clear()
    main._auto_sync_checked.clear()

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app, base_url="http://localhost") as c:
        yield c
    main.app.dependency_overrides.clear()
    get_settings.cache_clear()


def connect(factory, profile_id, *, steam=True, gog=False, nintendo=None):
    with factory() as db:
        if steam:
            save_credentials(db, profile_id, "steam", {"steam_id": "7" * 17})
        if gog:
            save_credentials(db, profile_id, "gog", {"refresh_token": "r", "access_token": "a"})
        if nintendo is not None:
            save_credentials(db, profile_id, "nintendo", {"session_token": "s", **nintendo})


def new_profile(client, factory, **kw):
    """Another library row; the client (no sign-in) uses the first one made."""
    with factory() as db:
        pid = create_profile(db, None).id
        db.commit()
    connect(factory, pid, **kw)
    return pid, {}


def add_run(factory, pid, *, hours_ago, status="completed", platform="steam"):
    with factory() as db:
        db.add(
            SyncRun(
                profile_id=pid,
                platform=platform,
                status=status,
                summary={},
                started_at=utcnow() - timedelta(hours=hours_ago),
            )
        )
        db.commit()


def runs(factory, pid):
    with factory() as db:
        return db.scalars(select(SyncRun).where(SyncRun.profile_id == pid).order_by(SyncRun.id)).all()


@pytest.mark.parametrize(
    ("store", "creds"),
    [("steam", {}), ("gog", {"steam": False, "gog": True}), ("nintendo", {"steam": False, "nintendo": {}})],
)
def test_opening_the_app_starts_a_first_sync_when_none_exists(client, factory, started, store, creds):
    pid, h = new_profile(client, factory, **creds)
    assert client.get("/api/v1/board", headers=h).status_code == 200
    assert [(r.platform, r.status) for r in runs(factory, pid)] == [(store, "queued")]
    assert started() == [runs(factory, pid)[0].id]


def test_a_nintendo_connection_that_needs_reconnecting_is_skipped(client, factory, started):
    pid, h = new_profile(client, factory, steam=False, nintendo={"needs_reconnect": True})
    client.get("/api/v1/board", headers=h)
    assert started() == [] and runs(factory, pid) == []


@pytest.mark.parametrize("status", ["completed", "failed"])
def test_a_recent_sync_is_left_alone(client, factory, started, status):
    pid, h = new_profile(client, factory)
    add_run(factory, pid, hours_ago=3, status=status)
    client.get("/api/v1/board", headers=h)
    assert len(runs(factory, pid)) == 1 and started() == []


def test_a_just_linked_store_is_queued_though_its_last_run_failed_recently(client, factory, started):
    pid, _ = new_profile(client, factory)
    add_run(factory, pid, hours_ago=1, status="failed")
    with factory() as db:
        profile = db.get(Profile, pid)
        assert main.queue_due_syncs(profile, db) == []
        assert main.queue_due_syncs(profile, db, "steam") == ["steam"]


@pytest.mark.parametrize("status", ["completed", "failed"])
def test_a_sync_older_than_a_day_is_refreshed(client, factory, started, status):
    pid, h = new_profile(client, factory)
    add_run(factory, pid, hours_ago=25, status=status)
    client.get("/api/v1/integrations", headers=h)
    assert [r.status for r in runs(factory, pid)] == [status, "queued"]
    assert len(started()) == 1


def test_nothing_starts_without_a_connected_store(client, factory, started):
    _, h = new_profile(client, factory, steam=False)
    client.get("/api/v1/board", headers=h)
    assert started() == []


def test_nothing_starts_while_the_server_has_no_igdb_credentials(client, factory, started, settings_env):
    settings_env(igdb_client_id="", igdb_client_secret="")
    _, h = new_profile(client, factory)
    client.get("/api/v1/board", headers=h)
    assert started() == []


def test_nothing_starts_for_steam_while_the_server_has_no_steam_key(client, factory, started, settings_env):
    settings_env(steam_api_key="")
    _, h = new_profile(client, factory)
    client.get("/api/v1/board", headers=h)
    assert started() == []


def test_a_running_sync_is_not_duplicated(client, factory, started):
    pid, h = new_profile(client, factory)
    add_run(factory, pid, hours_ago=25)
    add_run(factory, pid, hours_ago=0.1, status="running")
    main._auto_sync_checked.clear()
    client.get("/api/v1/board", headers=h)
    assert started() == []


def test_the_database_is_checked_at_most_every_few_minutes(client, factory, started):
    pid, h = new_profile(client, factory)
    add_run(factory, pid, hours_ago=3)
    client.get("/api/v1/board", headers=h)
    with factory() as db:  # the last sync becomes stale right after the check
        db.get(SyncRun, runs(factory, pid)[0].id).started_at = utcnow() - timedelta(hours=30)
        db.commit()
    client.get("/api/v1/board", headers=h)
    assert started() == []
    main._auto_sync_checked.clear()
    client.get("/api/v1/board", headers=h)
    assert len(started()) == 1


def test_zero_hours_turns_it_off(client, factory, started, monkeypatch):
    monkeypatch.setenv("AUTO_SYNC_HOURS", "0")
    get_settings.cache_clear()
    _, h = new_profile(client, factory)
    client.get("/api/v1/board", headers=h)
    assert started() == []


def test_manual_sync_is_not_blocked_by_the_automatic_check(client, factory, started):
    pid, h = new_profile(client, factory)
    response = client.post("/api/v1/sync/steam", headers=h)
    assert response.status_code == 202
    assert len(runs(factory, pid)) == 1


def test_a_broken_check_never_breaks_the_request(client, factory, started, monkeypatch):
    _, h = new_profile(client, factory)

    def boom(*_args, **_kw):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(main, "integration_status", boom)
    main._auto_sync_checked.clear()
    assert client.get("/api/v1/board", headers=h).status_code == 200


def test_board_reports_the_stores_it_queued_and_the_ones_still_running(client, factory, started):
    pid, h = new_profile(client, factory)
    # The very request that queues the auto-sync already says so, with no race against /sync/runs.
    assert client.get("/api/v1/board", headers=h).json()["syncing"] == ["steam"]
    run_id = started()[0]
    with factory() as db:
        db.get(SyncRun, run_id).status = "running"
        db.commit()
    assert client.get("/api/v1/board", headers=h).json()["syncing"] == ["steam"]
    with factory() as db:
        db.get(SyncRun, run_id).status = "completed"
        db.commit()
    assert client.get("/api/v1/board", headers=h).json()["syncing"] == []


def test_board_does_not_report_another_profiles_or_finished_runs(client, factory, started):
    pid, h = new_profile(client, factory)
    other, _ = new_profile(client, factory)
    add_run(factory, pid, hours_ago=0)  # a recent Steam sync, so no automatic one starts
    add_run(factory, other, hours_ago=0, status="running", platform="psn")
    add_run(factory, pid, hours_ago=0, status="completed", platform="gog")
    assert client.get("/api/v1/board", headers=h).json()["syncing"] == []
