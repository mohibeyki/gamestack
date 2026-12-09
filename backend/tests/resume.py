from app.board import create_profile
from app.integrations import credentials_for, save_credentials
from app.models import SyncRun
from tests.helpers import _run_unlimited, library_snapshot, queue_run, run_in_steps


def assert_resumed_sync_equals_one_run(factory, platform, connected_profile_id, set_store, *models):
    """Gives two copies of a connected profile the same first sync (`set_store(False)` sets the fake store), changes
    the fake store with `set_store(True)`, then syncs again: one copy without a budget, one in one-item steps. The stored rows and the summary must match."""
    outcomes = []
    for budget in (None, 1.5):
        with factory() as db:
            profile_id = create_profile(db, None).id
            save_credentials(db, profile_id, platform, credentials_for(db, connected_profile_id, platform))
        set_store(False)
        first_id = queue_run(factory, profile_id, platform=platform)
        _run_unlimited(factory, first_id)
        set_store(True)
        second_id = queue_run(factory, profile_id, platform=platform)
        steps = run_in_steps(factory, second_id, budget) if budget else _run_unlimited(factory, second_id)
        with factory() as db:
            second = db.get(SyncRun, second_id)
            assert second.status == "completed", second.error_message
            outcomes.append((steps, second.summary, library_snapshot(factory, profile_id, *models)))
    (_, summary_all, library_all), (steps, summary_steps, library_steps) = outcomes
    assert steps > 3
    assert summary_steps == summary_all
    assert library_steps == library_all
