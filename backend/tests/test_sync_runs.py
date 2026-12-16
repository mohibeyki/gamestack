"""The resumable sync engine: claims and leases, steps that resume, and progress."""

from datetime import timedelta

import pytest
from sqlalchemy import update

from app import runs
from app.models import Profile, SyncRun, utcnow
from tests.helpers import fake_store, queue_run

ITEMS = list(range(10))


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def three_phase_store(monkeypatch, clock=None):
    """Three phases over the same 10 items; each item takes one tick of `clock` and adds to its phase's count."""

    def phase(name):
        def work(ctx):
            for item in ctx.each(ITEMS, key=lambda i: i):
                ctx.counts[name] = ctx.counts.get(name, 0) + item
                if clock:
                    clock.now += 1
            return not ctx.out_of_time

        return work

    fake_store(monkeypatch, phase("a"), phase("b"), phase("c"))


def summary_of(factory, run_id):
    with factory() as db:
        run = db.get(SyncRun, run_id)
        return run.status, run.summary


def drive(factory, run_id, clock, budget):
    """Steps until the run ends; returns how many steps it took."""
    steps = 0
    with factory() as db:
        while db.get(SyncRun, run_id, populate_existing=True).status in ("queued", "running"):
            claimed = runs.claim(db, run_id=run_id)
            assert claimed
            runs.advance(db, claimed.run_id, claimed.token, budget, clock)
            steps += 1
    return steps


def test_a_run_resumed_in_steps_ends_with_the_summary_of_an_unlimited_run(factory, monkeypatch):
    clock = Clock()
    three_phase_store(monkeypatch, clock)
    unlimited = queue_run(factory)
    with factory() as db:
        runs.run_sync(db, unlimited)
    stepped = queue_run(factory)
    assert drive(factory, stepped, clock, budget=3) > 3
    assert summary_of(factory, stepped) == summary_of(factory, unlimited)
    status, summary = summary_of(factory, stepped)
    assert status == "completed" and summary["a"] == summary["b"] == summary["c"] == sum(ITEMS)


def test_each_step_stops_at_the_deadline_and_hands_the_run_back(factory, monkeypatch):
    clock = Clock()
    three_phase_store(monkeypatch, clock)
    run_id = queue_run(factory)
    with factory() as db:
        claimed = runs.claim(db)
        runs.advance(db, claimed.run_id, claimed.token, 3, clock)
        run = db.get(SyncRun, run_id, populate_existing=True)
    assert run.status == "running" and run.lease_until is None and run.attempts == 0
    assert run.state["phase"] == 0 and run.state["cursor"] == 2 and run.summary["a"] == 0 + 1 + 2


def test_two_claims_of_one_run_have_one_winner(factory):
    run_id = queue_run(factory)
    with factory() as db1, factory() as db2:
        first = runs.claim(db1, run_id=run_id)
        assert first and first.run_id == run_id
        assert runs.claim(db2, run_id=run_id) is None
    assert runs.claim(factory(), run_id=999) is None


def test_a_profile_with_a_live_run_gets_no_second_one(factory):
    first = queue_run(factory, platform="fake")
    with factory() as db:
        profile_id = db.get(SyncRun, first).profile_id
    queue_run(factory, profile_id, platform="other")
    with factory() as db:
        assert runs.claim(db, profile_id).run_id == first
        assert runs.claim(db, profile_id) is None


def expire_lease(factory, run_id):
    with factory() as db:
        db.execute(update(SyncRun).where(SyncRun.id == run_id).values(lease_until=utcnow() - timedelta(seconds=1)))
        db.commit()


def test_a_run_whose_lease_ended_is_claimed_again_with_more_attempts(factory):
    run_id = queue_run(factory)
    with factory() as db:
        assert runs.claim(db).run_id == run_id
        assert runs.claim(db) is None  # the lease is alive
    expire_lease(factory, run_id)
    with factory() as db:
        assert runs.claim(db).run_id == run_id
        assert db.get(SyncRun, run_id, populate_existing=True).attempts == 2


def test_a_run_interrupted_again_and_again_fails(factory, monkeypatch):
    fake_store(monkeypatch, lambda ctx: True)
    run_id = queue_run(factory)
    for _ in range(runs.MAX_ATTEMPTS):
        with factory() as db:
            assert runs.claim(db)
        expire_lease(factory, run_id)
    with factory() as db:
        claimed = runs.claim(db)
        runs.advance(db, claimed.run_id, claimed.token, None)
        run = db.get(SyncRun, run_id, populate_existing=True)
    assert run.status == "failed" and run.error_message == runs.GIVE_UP_MESSAGE and run.finished_at


def test_a_step_that_lost_its_lease_writes_nothing_more(factory, monkeypatch):
    seen = []

    def slow(ctx):
        expire_lease(factory, ctx.run.id)
        with factory() as other:
            seen.append(runs.claim(other))
        ctx.counts["late"] = 1
        runs.progress_stage("late stage")
        return True

    fake_store(monkeypatch, slow, lambda ctx: pytest.fail("the lost step went on"))
    run_id = queue_run(factory)
    with factory() as db:
        claimed = runs.claim(db)
        runs.advance(db, claimed.run_id, claimed.token, None)
    assert seen[0].run_id == run_id
    with factory() as db:
        run = db.get(SyncRun, run_id)
        assert run.status == "running" and run.lease_token == seen[0].token
        assert run.state == {} and run.summary == {} and run.progress_stage != "late stage"


def test_starting_a_sync_twice_gives_409_and_a_finished_one_can_start_again(client, factory):
    from app.integrations import save_credentials

    with factory() as db:
        save_credentials(db, client_profile(factory, client), "gog", {"refresh_token": "r"})
    assert client.post("/api/v1/sync/gog").status_code == 202
    second = client.post("/api/v1/sync/gog")
    assert second.status_code == 409 and "already in progress" in second.json()["detail"]
    with factory() as db:
        db.execute(update(SyncRun).values(status="completed"))
        db.commit()
    assert client.post("/api/v1/sync/gog").status_code == 202


def test_a_step_drives_the_next_run_and_reports_what_is_pending(client, factory, monkeypatch):
    fake_store(monkeypatch, lambda ctx: True)
    run_id = queue_run(factory, client_profile(factory, client))
    body = client.post("/api/v1/sync/step").json()
    assert body["advanced"] == run_id and body["pending"] is False
    assert body["runs"][0]["id"] == run_id and body["runs"][0]["status"] == "completed"
    assert client.post("/api/v1/sync/step").json() == {"runs": body["runs"], "advanced": None, "pending": False}


def client_profile(factory, client):
    client.get("/api/v1/board")
    with factory() as db:
        return db.query(Profile).first().id


# --- progress ---------------------------------------------------------------------------------------------------


def progress_of(factory, run_id):
    with factory() as db:
        run = db.get(SyncRun, run_id)
        return run.progress_stage, run.progress_done, run.progress_total


def test_progress_writes_a_stage_at_once_and_counts_at_most_once_a_second(factory):
    run_id = queue_run(factory)
    clock = Clock()
    with factory() as db:
        progress = runs.Progress(db, run_id, clock=clock)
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


def test_a_running_sync_shows_its_progress_through_the_api(client, factory, monkeypatch):
    seen = []

    def work(ctx):
        runs.progress_stage("Reading trophy lists", 4)
        seen.append(client.get(f"/api/v1/sync/runs/{ctx.run.id}").json())
        return True

    fake_store(monkeypatch, work)
    run_id = queue_run(factory)
    with factory() as db:
        runs.run_sync(db, run_id)
        runs.progress_stage("outside a run")  # no sync in this context: ignored
    assert seen[0]["status"] == "running"
    assert seen[0]["progress"] == {"stage": "Reading trophy lists", "done": 0, "total": 4}
    listed = client.get("/api/v1/sync/runs").json()["runs"]
    assert listed[0]["status"] == "completed"
    assert listed[0]["progress"] == {"stage": None, "done": None, "total": None}


def test_a_failed_sync_clears_its_progress(factory, monkeypatch):
    def work(ctx):
        runs.progress_stage("Reading trophy lists", 4)
        raise RuntimeError("boom")

    fake_store(monkeypatch, work)
    run_id = queue_run(factory)
    with factory() as db:
        runs.run_sync(db, run_id)
    assert progress_of(factory, run_id) == (None, None, None)


def test_a_queued_run_has_empty_progress(client, factory):
    run_id = queue_run(factory)
    assert client.get(f"/api/v1/sync/runs/{run_id}").json()["progress"] == {"stage": None, "done": None, "total": None}


def test_a_phase_that_lost_its_lease_stops_without_more_writes(factory, monkeypatch):
    reached_after_loss = []

    def phase(ctx):
        with factory() as other:
            other.execute(update(SyncRun).where(SyncRun.id == ctx.run.id).values(lease_token="someone-else"))
            other.commit()
        runs.progress_stage("More work", 5)
        reached_after_loss.append(True)
        return True

    fake_store(monkeypatch, phase)
    run_id = queue_run(factory)
    with factory() as db:
        runs.run_sync(db, run_id)
    assert reached_after_loss == []
    with factory() as db:
        run = db.get(SyncRun, run_id)
        assert (run.status, run.lease_token, run.progress_stage) == ("running", "someone-else", "Phase 0")


def test_a_stale_queued_run_is_failed_and_no_longer_blocks_a_new_one(factory):
    with factory() as db:
        profile = Profile()
        db.add(profile)
        db.commit()
        profile_id = profile.id
    old = utcnow() - timedelta(hours=runs.STALE_RUN_HOURS + 1)
    stale_id = queue_run(factory, profile_id, started_at=old)
    with factory() as db:
        runs.fail_stale_runs(db, profile_id)
        stale = db.get(SyncRun, stale_id)
        assert (stale.status, stale.error_message) == ("failed", runs.STALE_MESSAGE)
        db.add(SyncRun(profile_id=profile_id, platform="fake", status="queued", summary={}))
        db.commit()


def test_a_run_of_an_unknown_platform_fails(factory):
    run_id = queue_run(factory, platform="no-such-store")
    with factory() as db:
        runs.run_sync(db, run_id)
    with factory() as db:
        assert db.get(SyncRun, run_id).status == "failed"
