# ruff: noqa: F811  (pytest fixtures shared from test_gog are re-declared as test arguments)
"""Sync run bookkeeping: the atomic claim, the startup cleanup and the heartbeat column migrations."""

import sqlite3
import subprocess
import sys

from sqlalchemy import create_engine, inspect

from app import runs
from app.database import Base
from app.models import Profile, SyncRun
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
        assert first is not None and first.status == "running"
        assert runs.claim_run(db2, run_id) is None
    assert runs.claim_run(factory(), 999) is None


def test_migration_0016_drops_the_heartbeat_and_matches_create_all(tmp_path):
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
    assert "heartbeat_at" not in shape(migrated)[0]
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT platform, status FROM sync_runs").fetchone() == ("steam", "completed")
    alembic("downgrade", "0015_dismissed_games")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT heartbeat_at FROM sync_runs").fetchone() == (None,)
    alembic("downgrade", "0008_gog_library")


def test_startup_fails_runs_left_over_from_a_dead_process(factory, monkeypatch):
    import asyncio

    from app import main

    monkeypatch.setattr(main, "SessionLocal", factory)

    queued, running, done = make_run(factory), make_run(factory, status="running"), make_run(factory, status="completed")

    async def start():
        async with main.lifespan(main.app):
            pass

    asyncio.run(start())
    with factory() as db:
        assert [db.get(SyncRun, i).status for i in (queued, running, done)] == ["failed", "failed", "completed"]
        assert db.get(SyncRun, running).error_message == "Interrupted by a server restart"


def test_a_run_that_already_failed_does_not_start(factory):
    run_id = make_run(factory, status="failed")
    with factory() as db:
        assert runs.claim_run(db, run_id) is None
