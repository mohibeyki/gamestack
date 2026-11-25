"""Sync run bookkeeping: the atomic claim, and the startup cleanup."""

import pytest

from app import runs
from app.models import Profile, SyncRun


@pytest.fixture
def fake(fake_gog):
    return fake_gog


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


def test_startup_fails_runs_left_over_from_a_dead_process(factory, monkeypatch):
    import asyncio

    from app import main

    monkeypatch.setattr(main, "SessionLocal", factory)

    queued, running, done = (
        make_run(factory),
        make_run(factory, status="running"),
        make_run(factory, status="completed"),
    )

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
