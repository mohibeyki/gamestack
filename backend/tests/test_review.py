# ruff: noqa: F811  (pytest fixtures shared from other test modules are re-declared as test arguments)
"""Year in review: finished games, trophies, playtime history limits, additions, genres and profile isolation."""

from datetime import date, datetime, timezone

from sqlalchemy import select

from app import review
from app.models import Achievement, BoardCard, BoardColumn, IGDBGame, PSNLibraryItem, SteamLibraryItem
from tests.test_activity import record, steam_item  # noqa: F401
from tests.test_psn import HEADER, client, factory, new_profile  # noqa: F401

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


def utc(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


def add_game(factory, igdb_id, name=None, genres=()):
    with factory() as db:
        db.add(
            IGDBGame(
                igdb_id=igdb_id,
                name=name or f"Game {igdb_id}",
                cover_url=f"//c/{igdb_id}.jpg",
                raw_data={"genres": [{"id": i, "name": g} for i, g in enumerate(genres)]},
            )
        )
        db.commit()


def add_card(factory, pid, igdb_id, finished=None, created=None, rating=None):
    with factory() as db:
        column = db.scalars(select(BoardColumn).where(BoardColumn.profile_id == pid)).first()
        db.add(
            BoardCard(
                profile_id=pid,
                igdb_id=igdb_id,
                column_id=column.id,
                position=igdb_id,
                finish_date=finished,
                user_rating=rating,
                **({"created_at": created} if created else {}),
            )
        )
        db.commit()


def trophies(factory, pid, store, key, item, rows):
    """rows: (id, earned_at or None, trophy_type, rarity)."""
    with factory() as db:
        for ach_id, when, kind, rarity in rows:
            db.add(
                Achievement(
                    profile_id=pid,
                    store=store,
                    item_key=item,
                    game_key=key,
                    achievement_id=ach_id,
                    name=ach_id,
                    earned=when is not None,
                    earned_at=when,
                    trophy_type=kind,
                    rarity=rarity,
                )  # fmt: skip
            )
        db.commit()


def get(client, h, year=2026):
    response = client.get(f"/api/v1/review/{year}", headers=h)
    assert response.status_code == 200, response.text
    return response.json()


def test_empty_year(client, factory):
    _, h = new_profile(client)
    body = get(client, h, 2019)
    assert body["empty"] and body["finished"] == {"count": 0, "games": []}
    assert body["playtime"] == {"available": False, "partial": False, "total_minutes": None, "top_games": []}
    assert len(body["by_month"]) == 12 and body["by_month"][0]["minutes"] is None
    assert body["achievements"] == {"unlocked": 0, "rarest": None} and body["genres"] == []


def test_year_is_validated_and_needs_a_profile(client, factory):
    _, h = new_profile(client)
    for bad in ("abc", 1800, 3000):
        assert client.get(f"/api/v1/review/{bad}", headers=h).status_code == 422
    assert client.get("/api/v1/review/2026").status_code == 401


def test_finished_games_months_and_genres(client, factory):
    pid, h = new_profile(client)
    add_game(factory, 1, "Alpha", ["RPG", "Adventure"])
    add_game(factory, 2, "Beta", ["RPG"])
    add_game(factory, 3, "Gamma", ["Puzzle"])
    add_game(factory, 4, "Delta")
    add_card(factory, pid, 1, date(2026, 3, 5), rating=5)
    add_card(factory, pid, 2, date(2026, 3, 1))
    add_card(factory, pid, 3, date(2025, 12, 31))
    add_card(factory, pid, 4)  # no finish date: not finished for the review
    body = get(client, h)
    assert [g["title"] for g in body["finished"]["games"]] == ["Beta", "Alpha"]
    assert body["finished"]["games"][1] == {
        "igdb_id": 1, "title": "Alpha", "cover_url": "//c/1.jpg", "finish_date": "2026-03-05", "user_rating": 5,
    }  # fmt: skip
    assert [m["finished"] for m in body["by_month"]] == [0, 0, 2] + [0] * 9
    assert body["by_month"][2]["month"] == "2026-03"
    assert body["genres"] == [{"name": "RPG", "count": 2}, {"name": "Adventure", "count": 1}]
    assert get(client, h, 2025)["finished"]["count"] == 1
    assert body["years"] == sorted(set(body["years"])) and {2025, 2026} <= set(body["years"])


def test_games_added_in_the_year(client, factory):
    pid, h = new_profile(client)
    add_game(factory, 1)
    add_game(factory, 2)
    add_card(factory, pid, 1, created=utc(2026, 2, 1))
    add_card(factory, pid, 2, created=utc(2025, 2, 1))
    body = get(client, h)
    assert body["added"]["count"] == 1 and [g["igdb_id"] for g in body["added"]["games"]] == [1]
    assert not body["empty"]


def test_unlocks_rarest_and_perfect_games(client, factory):
    pid, h = new_profile(client)
    for i in (1, 2, 3, 4):
        add_game(factory, i)
    with factory() as db:
        db.add(SteamLibraryItem(profile_id=pid, app_id="10", source_title="a", igdb_id=1))
        db.add(SteamLibraryItem(profile_id=pid, app_id="20", source_title="b", igdb_id=2))
        db.add(SteamLibraryItem(profile_id=pid, app_id="30", source_title="c", igdb_id=3))
        db.add(PSNLibraryItem(profile_id=pid, title_id="PPSA1", source_title="d", igdb_id=4))
        db.commit()
    # 1: every achievement earned, the last one in 2026 -> a 100% in 2026
    trophies(factory, pid, "steam", "10", "10", [("a", utc(2025, 5, 1), None, 50.0), ("b", utc(2026, 1, 9), None, 3.5)])
    # 2: completed, but in 2025
    trophies(
        factory, pid, "steam", "20", "20", [("a", utc(2025, 5, 1), None, 40.0), ("b", utc(2025, 6, 1), None, None)]
    )
    # 3: not complete
    trophies(factory, pid, "steam", "30", "30", [("a", utc(2026, 2, 1), None, 9.0), ("b", None, None, 1.0)])
    # 4: platinum in 2026 ahead of a DLC trophy still locked
    trophies(factory, pid, "psn", "NPWR1_00", "PPSA1", [
        ("0", utc(2026, 7, 2), "platinum", 1.2), ("1", utc(2026, 6, 1), "bronze", 60.0), ("2", None, "gold", 20.0),
    ])  # fmt: skip
    body = get(client, h)
    assert body["achievements"]["unlocked"] == 4
    assert body["achievements"]["rarest"]["name"] == "0" and body["achievements"]["rarest"]["rarity"] == 1.2
    assert body["perfect"]["count"] == 2 and body["perfect"]["platinums"] == 1
    assert [(g["igdb_id"], g["kind"], g["store"]) for g in body["perfect"]["games"]] == [
        (1, "complete", "steam"),
        (4, "platinum", "psn"),
    ]
    assert [m["unlocks"] for m in body["by_month"]][:7] == [1, 1, 0, 0, 0, 1, 1]
    assert get(client, h, 2025)["perfect"]["count"] == 1
    assert 2025 in body["years"]


def snapshot(factory, pid, minutes, when, igdb_id=1):
    record(factory, pid, [("10", igdb_id, minutes)], when)


def test_playtime_from_snapshots_partial_and_unavailable(client, factory):
    pid, h = new_profile(client)
    add_game(factory, 1, "Alpha")
    add_game(factory, 2, "Beta")
    steam_item(factory, pid, "10", 1)
    snapshot(factory, pid, 100, utc(2026, 3, 10))  # baseline
    snapshot(factory, pid, 160, utc(2026, 3, 20))
    snapshot(factory, pid, 400, utc(2026, 5, 2))
    record(factory, pid, [("20", 2, 10)], utc(2026, 4, 1))
    record(factory, pid, [("20", 2, 50)], utc(2026, 4, 2))
    with factory() as db:
        year = review.review(db, pid, 2026, NOW)
        past = review.review(db, pid, 2025, NOW)
        future = review.review(db, pid, 2027, NOW)
    assert year["playtime"]["available"] and year["playtime"]["partial"]
    assert year["playtime"]["total_minutes"] == 60 + 240 + 50  # Beta's first session counts: 0 then 10 then 50
    assert [(g["title"], g["minutes"]) for g in year["playtime"]["top_games"]] == [("Alpha", 300), ("Beta", 50)]
    assert [m["minutes"] for m in year["by_month"]][2:5] == [60, 50, 240]
    assert not year["empty"]
    assert past["playtime"]["available"] is False and past["playtime"]["total_minutes"] is None
    assert future["playtime"]["available"] is False


def test_playtime_is_complete_when_history_predates_the_year(client, factory):
    pid, h = new_profile(client)
    add_game(factory, 1)
    steam_item(factory, pid, "10", 1)
    snapshot(factory, pid, 100, utc(2025, 12, 1))
    snapshot(factory, pid, 130, utc(2025, 12, 30))
    snapshot(factory, pid, 200, utc(2026, 1, 3))  # measured against the December snapshot
    with factory() as db:
        playtime = review.review(db, pid, 2026, NOW)["playtime"]
    assert playtime["available"] and not playtime["partial"] and playtime["total_minutes"] == 70


def test_review_is_isolated_between_profiles(client, factory):
    a, ha = new_profile(client, "Alice")
    b, hb = new_profile(client, "Bob")
    add_game(factory, 1, "Alpha", ["RPG"])
    add_card(factory, a, 1, date(2026, 3, 5), created=utc(2026, 1, 1))
    add_card(factory, b, 1, None)
    with factory() as db:
        db.add(SteamLibraryItem(profile_id=a, app_id="10", source_title="a", igdb_id=1))
        db.commit()
    trophies(factory, a, "steam", "10", "10", [("a", utc(2026, 1, 9), None, 3.5)])
    record(factory, a, [("10", 1, 0)], utc(2026, 1, 1))
    record(factory, a, [("10", 1, 90)], utc(2026, 2, 1))
    mine = get(client, ha)
    assert mine["finished"]["count"] == 1 and mine["added"]["count"] == 1 and mine["perfect"]["count"] == 1
    assert mine["playtime"]["available"]
    theirs = get(client, hb)
    assert theirs["finished"]["count"] == 0 and theirs["achievements"]["unlocked"] == 0
    assert theirs["playtime"]["available"] is False and theirs["genres"] == []
    assert theirs["added"]["count"] == 1  # only Bob's own card


def test_years_come_from_actual_data_in_each_source(client, factory):
    pid, h = new_profile(client)
    add_game(factory, 1)
    add_game(factory, 2)
    add_game(factory, 3)
    steam_item(factory, pid, "10", 1)
    add_card(factory, pid, 1, date(2019, 6, 1), created=utc(2020, 1, 2))
    add_card(factory, pid, 2, created=utc(2020, 12, 31, 23))
    add_card(factory, pid, 3, created=utc(2021, 1, 1, 0))
    trophies(factory, pid, "steam", "10", "10", [("a", utc(2022, 5, 5), None, None), ("b", None, None, None)])
    record(factory, pid, [("10", 1, 5)], utc(2023, 3, 3))
    record(factory, pid, [("10", 1, 9)], utc(2025, 3, 3))
    with factory() as db:
        assert review.years_with_data(db, pid) == [2019, 2020, 2021, 2022, 2023, 2025]  # no 2024: nothing happened
