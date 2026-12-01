"""Sync run bookkeeping: the atomic claim, and the startup cleanup."""

import pytest

from app import runs
from app.models import Profile, SyncRun


@pytest.fixture
def fake(fake_gog):
    return fake_gog


def make_run(factory, platform="gog", status="queued", **fields):
    with factory() as db:
        profile = db.query(Profile).first() or Profile()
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


# --- progress ---------------------------------------------------------------------------------------------------


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def progress_of(factory, run_id):
    with factory() as db:
        run = db.get(SyncRun, run_id)
        return run.progress_stage, run.progress_done, run.progress_total


def test_progress_writes_a_stage_at_once_and_counts_at_most_once_a_second(factory):
    run_id = make_run(factory, status="running")
    clock = Clock()
    with factory() as db:
        progress = runs.Progress(db, run_id, clock)
        progress.stage("Reading trophy lists", 100)
        assert progress_of(factory, run_id) == ("Reading trophy lists", 0, 100)
        progress.step(1)  # too soon after the stage write
        clock.now = 0.5
        progress.step(2)
        assert progress_of(factory, run_id) == ("Reading trophy lists", 0, 100)
        clock.now = 1.0
        progress.step(3)
        assert progress_of(factory, run_id) == ("Reading trophy lists", 3, 100)
        clock.now = 1.9
        progress.step(9)
        assert progress_of(factory, run_id)[1] == 3
        clock.now = 2.1
        progress.step(10)
        assert progress_of(factory, run_id)[1] == 10
        progress.stage("Matching games")  # a stage without a countable total
        assert progress_of(factory, run_id) == ("Matching games", None, None)


def test_a_running_sync_shows_its_progress_through_the_api(client, factory):
    run_id = make_run(factory, status="queued")
    seen = []

    def work(profile_id, counts, skipped):
        runs.progress_stage("Reading trophy lists", 4)
        seen.append(client.get(f"/api/v1/sync/runs/{run_id}").json())
        return {}

    with factory() as db:
        runs.run_job(db, run_id, (), {}, work)
        runs.progress_stage("outside a run")  # no sync in this context: ignored
    assert seen[0]["status"] == "running"
    assert seen[0]["progress"] == {"stage": "Reading trophy lists", "done": 0, "total": 4}
    listed = client.get("/api/v1/sync/runs").json()["runs"]
    assert listed[0]["status"] == "completed" and "progress" in listed[0]


def test_a_queued_run_has_empty_progress(client, factory):
    run_id = make_run(factory)
    assert client.get(f"/api/v1/sync/runs/{run_id}").json()["progress"] == {"stage": None, "done": None, "total": None}


def test_syncs_queued_after_sign_in_run_in_order_and_one_failure_does_not_stop_the_rest(factory, monkeypatch):
    from app import main
    from app.models import User

    with factory() as db:
        user = User(display_name="Ann")
        db.add(user)
        db.flush()
        db.add(Profile(user_id=user.id))
        db.commit()
        user_id = user.id
    order = []

    def broken(_):
        order.append("steam")
        raise RuntimeError("boom")

    def queue_two(background_tasks, profile, db, linked):
        background_tasks.add_task(broken, 1)
        background_tasks.add_task(order.append, "psn")

    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "queue_due_syncs", queue_two)
    main.sync_after_sign_in(user_id)
    assert order == ["steam", "psn"]


def test_the_provider_just_linked_is_passed_to_the_due_sync_check(factory, monkeypatch):
    from app import main
    from app.models import User

    with factory() as db:
        user = User(display_name="Ann")
        db.add(user)
        db.flush()
        db.add(Profile(user_id=user.id))
        db.commit()
        user_id = user.id
    seen = []
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "queue_due_syncs", lambda tasks, profile, db, linked: seen.append(linked))
    main.sync_after_sign_in(user_id, "xbox")
    assert seen == ["xbox"]
