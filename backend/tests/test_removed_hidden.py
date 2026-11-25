# ruff: noqa: F811  (pytest fixtures shared from other test modules are re-declared as test arguments)
"""A removed (dismissed) game is hidden from every list and total built from achievements and playtime history."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app import activity, main, review
from app.models import DismissedGame
from tests.test_achievements import ach, put, seed_library, t  # noqa: F401
from tests.test_activity import at, game, record, steam_item  # noqa: F401
from tests.test_psn import client, factory, new_profile  # noqa: F401
from tests.test_review import NOW, add_game, trophies, utc


@pytest.fixture
def frozen(monkeypatch):
    real = activity.activity
    monkeypatch.setattr(main.activity_data, "activity", lambda db, pid, days=90, now=None: real(db, pid, days, at(0)))


def dismiss(factory, pid, igdb_id):
    with factory() as db:
        db.add(DismissedGame(profile_id=pid, igdb_id=igdb_id))
        db.commit()


def test_achievement_lists_and_totals_skip_removed_games(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid, 500, steam_app="10")
    seed_library(factory, pid, 501, steam_app="20")
    now = datetime.now(timezone.utc)
    put(factory, pid, [ach("a", "Kept", earned=True, at=now, rarity=5)], key="10")
    put(factory, pid, [ach("b", "Gone", earned=True, at=now, rarity=0.1), ach("c", "Gone 2")], key="20")
    dismiss(factory, pid, 501)
    recent = client.get("/api/v1/achievements/recent", headers=h).json()["unlocks"]
    assert [u["name"] for u in recent] == ["Kept"]
    stats = client.get("/api/v1/stats", headers=h).json()["achievements"]
    assert (stats["total"], stats["unlocked"]) == (1, 1)
    assert [r["name"] for r in stats["rarest"]] == ["Kept"]
    assert sum(m["count"] for m in stats["by_month"]) == 1
    # The detail page of the removed game still works.
    detail = client.get("/api/v1/games/501/achievements", headers=h).json()
    assert detail["stores"][0]["summary"]["total"] == 2


def test_year_in_review_skips_removed_games(client, factory):
    pid, h = new_profile(client)
    for i in (1, 2):
        add_game(factory, i, f"Game {i}")
        steam_item(factory, pid, str(i * 10), i)
    trophies(factory, pid, "steam", "10", "10", [("a", utc(2026, 1, 9), None, 50.0)])
    trophies(factory, pid, "steam", "20", "20", [("a", utc(2026, 2, 9), None, 0.5)])
    record(factory, pid, [("10", 1, 100), ("20", 2, 100)], utc(2026, 3, 1))
    record(factory, pid, [("10", 1, 160), ("20", 2, 160)], utc(2026, 3, 2))
    with factory() as db:
        before = review.review(db, pid, 2026, NOW)
    assert before["achievements"]["unlocked"] == 2 and before["perfect"]["count"] == 2
    assert before["playtime"]["total_minutes"] == 120
    dismiss(factory, pid, 2)
    with factory() as db:
        body = review.review(db, pid, 2026, NOW)
    assert body["achievements"]["unlocked"] == 1 and body["achievements"]["rarest"]["igdb_id"] == 1
    assert [g["igdb_id"] for g in body["perfect"]["games"]] == [1]
    assert [g["igdb_id"] for g in body["playtime"]["top_games"]] == [1]
    assert body["playtime"]["total_minutes"] == 60
    assert sum(m["unlocks"] for m in body["by_month"]) == 1
    assert sum(m["minutes"] for m in body["by_month"]) == 60


def test_activity_skips_removed_games_but_keeps_unmatched_items(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1, "Alpha")
    game(factory, 2, "Beta")
    steam_item(factory, pid, "10", 1)
    steam_item(factory, pid, "11", 2)
    steam_item(factory, pid, "12", None)
    record(factory, pid, [("10", 1, 0), ("11", 2, 0), ("12", None, 0)], at(3))
    record(factory, pid, [("10", 1, 20), ("11", 2, 50), ("12", None, 400)], at(1))
    dismiss(factory, pid, 2)
    body = client.get("/api/v1/activity", params={"days": 7}, headers=h).json()
    assert [(g["igdb_id"], g["minutes"]) for g in body["games"]] == [(1, 20)]
    assert body["total_minutes"] == 420
    assert sum(d["minutes"] for d in body["by_day"]) == 420


def test_years_ignore_snapshots_of_removed_games(client, factory):
    pid, h = new_profile(client)
    add_game(factory, 1)
    steam_item(factory, pid, "10", 1)
    record(factory, pid, [("10", 1, 5)], utc(2024, 3, 1))
    with factory() as db:
        assert 2024 in review.years_with_data(db, pid)
    dismiss(factory, pid, 1)
    with factory() as db:
        assert 2024 not in review.years_with_data(db, pid)
        assert db.scalars(select(DismissedGame)).all()
