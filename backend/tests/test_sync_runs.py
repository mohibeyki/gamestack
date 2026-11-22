# ruff: noqa: F811  (pytest fixtures shared from test_gog are re-declared as test arguments)
"""Sync run bookkeeping: atomic claim, heartbeat-based staleness and the 0009 migration."""

import sqlite3
import subprocess
import sys
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, inspect

from app import gog, psn, runs, steam
from app.database import Base
from app.models import Profile, SyncRun, utcnow
from tests.test_gog import BACKEND, client, connect, factory, fake, fake_igdb, new_profile, product  # noqa: F401


def make_run(factory, platform="gog", status="queued", **fields):
    with factory() as db:
        profile = db.query(Profile).first() or Profile(name="Me", name_key="me")
        db.add(profile)
        db.flush()
        run = SyncRun(profile_id=profile.id, platform=platform, status=status, summary={}, **fields)
        db.add(run)
        db.commit()
        return run.id


def test_only_one_claim_wins(factory):
    run_id = make_run(factory)
    with factory() as db1, factory() as db2:
        first = runs.claim_run(db1, run_id)
        assert first is not None and first.status == "running" and first.heartbeat_at is not None
        assert runs.claim_run(db2, run_id) is None
    assert runs.claim_run(factory(), 999) is None


@pytest.mark.parametrize("module", [steam, psn, gog])
def test_a_run_that_is_no_longer_queued_does_nothing(factory, monkeypatch, module):
    def forbidden(*_a, **_k):
        raise AssertionError("a stale-marked run must not touch the store")

    for name in ("credentials_for", "_access_token"):
        if hasattr(module, name):
            monkeypatch.setattr(module, name, forbidden)
    run_id = make_run(factory, platform="steam", status="failed", error_message="Timed out")
    with factory() as db:
        module.run_sync(db, run_id)
        run = db.get(SyncRun, run_id)
        assert run.status == "failed" and run.error_message == "Timed out" and run.finished_at is None


def test_a_run_marked_stale_by_a_new_request_never_starts(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "A")]
    fake_igdb(monkeypatch, {})
    old = client.post("/api/v1/sync/gog", headers=h).json()["id"]
    with factory() as db:
        db.get(SyncRun, old).started_at = utcnow() - timedelta(minutes=31)
        db.commit()
    assert client.post("/api/v1/sync/gog", headers=h).status_code == 202
    fetched = len(fake.calls)
    with factory() as db:
        assert db.get(SyncRun, old).status == "failed"
        gog.run_sync(db, old)
        assert db.get(SyncRun, old).status == "failed"
    assert len(fake.calls) == fetched  # no request went to GOG


def test_staleness_follows_the_heartbeat_not_the_start_time(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    run_id = client.post("/api/v1/sync/gog", headers=h).json()["id"]
    long_ago, minute_ago = utcnow() - timedelta(hours=2), utcnow() - timedelta(minutes=1)
    with factory() as db:  # running for two hours but still reporting progress
        run = db.get(SyncRun, run_id)
        run.status, run.started_at, run.heartbeat_at = "running", long_ago, minute_ago
        db.commit()
    assert client.post("/api/v1/sync/gog", headers=h).status_code == 409
    with factory() as db:  # progress stopped
        db.get(SyncRun, run_id).heartbeat_at = utcnow() - timedelta(minutes=45)
        db.commit()
    assert client.post("/api/v1/sync/gog", headers=h).status_code == 202
    with factory() as db:
        assert db.get(SyncRun, run_id).status == "failed"


def test_heartbeat_is_throttled_and_only_touches_a_running_run(factory, monkeypatch):
    run_id = make_run(factory)
    with factory() as db:
        run = runs.claim_run(db, run_id)
        first = run.heartbeat_at
        beat = runs.heartbeat(db, run_id)
        beat()  # too soon
        assert db.get(SyncRun, run_id, populate_existing=True).heartbeat_at == first
        monkeypatch.setattr(runs, "HEARTBEAT_EVERY", 0)
        beat()
        assert db.get(SyncRun, run_id, populate_existing=True).heartbeat_at > first
        db.get(SyncRun, run_id).status = "failed"
        db.commit()
        late = db.get(SyncRun, run_id).heartbeat_at
        beat()
        assert db.get(SyncRun, run_id, populate_existing=True).heartbeat_at == late


def test_migration_0009_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0008_gog_library")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO sync_runs (profile_id,platform,status,started_at,summary) "
            "VALUES (1,'steam','completed','2026-01-01','{}')"
        )
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns("sync_runs")},
            sorted(i["name"] for i in insp.get_indexes("sync_runs")),
        )

    assert shape(migrated) == shape(fresh)
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT heartbeat_at FROM sync_runs").fetchone() == (None,)
    alembic("downgrade", "0008_gog_library")
