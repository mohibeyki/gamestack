# ruff: noqa: F811  (pytest fixtures shared from other test modules are re-declared as test arguments)
"""Playtime snapshots and the activity history: sync recording, derived activity, the API, cleanup and the migration."""

import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, inspect, select

from app import activity
from app.database import Base
from app.models import IGDBGame, PlaytimeSnapshot, PSNLibraryItem, SteamLibraryItem
from tests.test_achievements import CREDS, FakeSteam, steam_fake, steam_sync  # noqa: F401  (fixtures)
from tests.test_psn import (  # noqa: F401  (fixtures)
    BACKEND,
    HEADER,
    client,
    connect,
    factory,
    fake,
    fake_igdb,
    new_profile,
    no_background,
    run_sync,
)

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


def at(days_ago, hour=12):
    day = (NOW - timedelta(days=days_ago)).date()
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


def snaps(factory, pid, store="steam"):
    with factory() as db:
        rows = db.scalars(
            select(PlaytimeSnapshot)
            .where(PlaytimeSnapshot.profile_id == pid, PlaytimeSnapshot.store == store)
            .order_by(PlaytimeSnapshot.id)
        ).all()
        return [(r.item_key, r.playtime_minutes) for r in rows]


def record(factory, pid, items, when, store="steam"):
    with factory() as db:
        added = activity.record_snapshots(db, pid, store, items, when)
        db.commit()
        return added


def game(factory, igdb_id, name=None):
    with factory() as db:
        db.add(IGDBGame(igdb_id=igdb_id, name=name or f"Game {igdb_id}", cover_url=f"//c/{igdb_id}.jpg", raw_data={}))
        db.commit()


def steam_item(factory, pid, app_id, igdb_id=None):
    with factory() as db:
        db.add(SteamLibraryItem(profile_id=pid, app_id=app_id, source_title=f"App {app_id}", igdb_id=igdb_id))
        db.commit()


def new_profile_id(factory):
    from app.models import Profile

    with factory() as db:
        profile = Profile(name="Solo", name_key="solo")
        db.add(profile)
        db.commit()
        return profile.id


def get_activity(client, h, days=90, now=NOW, monkeypatch=None):
    return client.get("/api/v1/activity", params={"days": days}, headers=h)


@pytest.fixture
def frozen(monkeypatch):
    """The API computes against the real clock; pin it to NOW."""
    from app import main

    real = activity.activity
    monkeypatch.setattr(main.activity_data, "activity", lambda db, pid, days=90, now=None: real(db, pid, days, NOW))


# ---------------------------------------------------------------------------------------------------
# recording


def test_first_snapshot_is_a_baseline_and_only_changes_add_rows(client, factory):
    pid, _ = new_profile(client)
    assert record(factory, pid, [("10", None, 600), ("11", None, 0), ("12", None, None)], at(3)) == 2
    assert record(factory, pid, [("10", None, 600), ("11", None, 0)], at(2)) == 0  # unchanged
    assert record(factory, pid, [("10", None, 660), ("11", None, 0)], at(1)) == 1
    assert snaps(factory, pid) == [("10", 600), ("11", 0), ("10", 660)]


def test_steam_sync_records_snapshots_only_when_playtime_changed(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    owned = [
        {"appid": 10, "name": "Alpha", "playtime_forever": 100},
        {"appid": 11, "name": "Beta", "playtime_forever": 0},
    ]
    steam_fake.player = {"10": [], "11": []}
    steam_sync(factory, pid, owned, monkeypatch)
    assert snaps(factory, pid) == [("10", 100), ("11", 0)]
    steam_sync(factory, pid, owned, monkeypatch)
    assert len(snaps(factory, pid)) == 2
    owned[0] = {**owned[0], "playtime_forever": 160}
    steam_sync(factory, pid, owned, monkeypatch)
    assert snaps(factory, pid)[2:] == [("10", 160)]


def test_removed_steam_item_keeps_its_snapshots(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    owned = [
        {"appid": 10, "name": "Alpha", "playtime_forever": 100},
        {"appid": 11, "name": "Beta", "playtime_forever": 5},
    ]
    steam_fake.player = {"10": [], "11": []}
    steam_sync(factory, pid, owned, monkeypatch)
    steam_sync(factory, pid, owned[:1], monkeypatch)
    assert snaps(factory, pid) == [("10", 100), ("11", 5)]


def psn_titles(fake, minutes):
    fake.titles = [
        {"titleId": "PPSA1", "name": "Game One", "category": "ps5_native_game", "playDuration": f"PT{minutes}M",
         "concept": {"id": 1}, "playCount": 1, "firstPlayedDateTime": "2024-01-01T10:00:00Z",
         "lastPlayedDateTime": "2024-02-01T10:00:00Z"}
    ]  # fmt: skip


def test_psn_sync_records_snapshots_only_when_playtime_changed(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {"Game One": 700})
    psn_titles(fake, 120)
    assert run_sync(client, factory, h)[0] == "completed"
    assert run_sync(client, factory, h)[0] == "completed"
    assert len(snaps(factory, pid, "psn")) == 1
    psn_titles(fake, 150)
    assert run_sync(client, factory, h)[0] == "completed"
    with factory() as db:
        key = db.scalars(select(PSNLibraryItem.title_id)).first()
    assert snaps(factory, pid, "psn") == [(key, 120), (key, 150)]
    fake.titles = []
    assert run_sync(client, factory, h)[0] == "completed"
    assert snaps(factory, pid, "psn") == [(key, 120), (key, 150)]  # the item is gone, its history stays


# ---------------------------------------------------------------------------------------------------
# derived activity


def test_activity_counts_positive_deltas_on_the_later_snapshot_day(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1, "Alpha")
    steam_item(factory, pid, "10", 1)
    record(factory, pid, [("10", 1, 1000)], at(10))  # baseline, not activity
    record(factory, pid, [("10", 1, 1060)], at(5, 23))
    record(factory, pid, [("10", 1, 1090)], at(0, 1))
    body = get_activity(client, h, 7).json()
    assert body["days"] == 7 and body["from"] == at(6).date().isoformat() and body["to"] == "2026-11-24"
    assert [d["minutes"] for d in body["by_day"]] == [0, 60, 0, 0, 0, 0, 30]
    assert body["total_minutes"] == 90
    assert body["games"] == [
        {"igdb_id": 1, "title": "Alpha", "cover_url": "//c/1.jpg", "minutes": 90,
         "last_active": "2026-11-24T01:00:00+00:00"}
    ]  # fmt: skip


def test_negative_deltas_are_ignored_and_a_recovery_is_not_counted_twice(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    for days_ago, minutes in [(6, 500), (5, 100), (4, 130), (3, 520)]:  # dip, then back above the old high
        record(factory, pid, [("10", 1, minutes)], at(days_ago))
    body = get_activity(client, h, 30).json()
    assert body["total_minutes"] == 20  # only what passed the high-water mark of 500
    assert [d["minutes"] for d in body["by_day"] if d["minutes"]] == [20]


def test_window_bounds_use_whole_utc_days_and_the_snapshot_before_the_window(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    record(factory, pid, [("10", 1, 100)], at(9))
    record(factory, pid, [("10", 1, 150)], at(7, 23))  # last day outside a 7-day window: 50 not counted there
    record(factory, pid, [("10", 1, 200)], datetime(2026, 11, 18, 0, 0, tzinfo=timezone.utc))  # first day inside
    record(
        factory, pid, [("10", 1, 230)], datetime(2026, 11, 24, 23, 59, tzinfo=timezone.utc)
    )  # last day (later today)
    week = get_activity(client, h, 7).json()
    assert week["by_day"][0] == {"date": "2026-11-18", "minutes": 50}  # delta from the snapshot before the window
    # the 23:59 snapshot is after "now" (15:00) and is not counted yet
    assert week["total_minutes"] == 50
    assert get_activity(client, h, 1).json()["total_minutes"] == 0
    assert get_activity(client, h, 30).json()["total_minutes"] == 50 + 50  # + the day-7 gain
    assert len(get_activity(client, h, 30).json()["by_day"]) == 30


def test_day_bucketing_is_utc(client, factory, frozen):
    pid, h = new_profile(client)
    steam_item(factory, pid, "10")
    plus_two = timezone(timedelta(hours=2))
    record(factory, pid, [("10", None, 10)], at(5))
    # 00:30 at UTC+2 on the 22nd is 22:30 UTC on the 21st
    record(factory, pid, [("10", None, 40)], datetime(2026, 11, 22, 0, 30, tzinfo=plus_two))
    days = {d["date"]: d["minutes"] for d in get_activity(client, h, 10).json()["by_day"]}
    assert days["2026-11-21"] == 30 and days["2026-11-22"] == 0


def test_games_sum_stores_sort_by_minutes_and_unmatched_items_only_count_in_days(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1, "Alpha")
    game(factory, 2, "Beta")
    steam_item(factory, pid, "10", 1)
    steam_item(factory, pid, "11", 2)
    steam_item(factory, pid, "12", None)
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id="PPSA1", source_title="Alpha PS", igdb_id=1))
        db.commit()
    record(factory, pid, [("10", 1, 0), ("11", 2, 0), ("12", None, 0)], at(3))
    record(factory, pid, [("PPSA1", 1, 0)], at(3), store="psn")
    record(factory, pid, [("10", 1, 20), ("11", 2, 50), ("12", None, 400)], at(1))
    record(factory, pid, [("PPSA1", 1, 40)], at(2), store="psn")
    body = get_activity(client, h, 7).json()
    assert [(g["igdb_id"], g["minutes"]) for g in body["games"]] == [(1, 60), (2, 50)]
    assert body["games"][0]["last_active"] == "2026-11-23T12:00:00+00:00"
    assert body["total_minutes"] == 60 + 50 + 400


def test_a_later_match_attributes_earlier_activity_to_the_game(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1, "Alpha")
    steam_item(factory, pid, "10", None)
    record(factory, pid, [("10", None, 0)], at(3))
    record(factory, pid, [("10", None, 25)], at(2))
    assert get_activity(client, h, 7).json()["games"] == []
    with factory() as db:
        db.get(SteamLibraryItem, (pid, "10")).igdb_id = 1
        db.commit()
    assert [(g["igdb_id"], g["minutes"]) for g in get_activity(client, h, 7).json()["games"]] == [(1, 25)]


def test_days_is_validated_and_defaults_to_90(client, factory, frozen):
    _, h = new_profile(client)
    assert len(client.get("/api/v1/activity", headers=h).json()["by_day"]) == 90
    for bad in (0, 367, "x"):
        assert client.get("/api/v1/activity", params={"days": bad}, headers=h).status_code == 422
    assert client.get("/api/v1/activity").status_code == 401


def test_activity_is_isolated_between_profiles(client, factory, frozen):
    a, ha = new_profile(client, "Alice")
    b, hb = new_profile(client, "Bob")
    game(factory, 1)
    steam_item(factory, a, "10", 1)
    steam_item(factory, b, "10", 1)
    record(factory, a, [("10", 1, 0)], at(3))
    record(factory, a, [("10", 1, 90)], at(1))
    assert get_activity(client, ha).json()["total_minutes"] == 90
    other = get_activity(client, hb).json()
    assert other["total_minutes"] == 0 and other["games"] == []
    assert client.get("/api/v1/games/1/activity", headers=hb).json()["playtime_history"] == []
    assert len(client.get("/api/v1/games/1/activity", headers=ha).json()["playtime_history"]) == 2


# ---------------------------------------------------------------------------------------------------
# one game


def test_game_history_is_cumulative_across_stores(client, factory):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    game(factory, 2)
    steam_item(factory, pid, "20", 2)
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id="PPSA1", source_title="x", igdb_id=1))
        db.commit()
    record(factory, pid, [("10", 1, 100), ("20", 2, 999)], at(4))
    record(factory, pid, [("10", 1, 130)], at(3))
    record(factory, pid, [("PPSA1", 1, 60)], at(2), store="psn")
    record(factory, pid, [("10", 1, 150)], at(1))
    body = client.get("/api/v1/games/1/activity", headers=h).json()
    assert body["igdb_id"] == 1
    assert [p["minutes"] for p in body["playtime_history"]] == [190, 210]  # starts once both stores have a baseline
    assert body["playtime_history"][0]["date"] == at(2).isoformat()
    assert client.get("/api/v1/games/999/activity", headers=h).status_code == 404


def test_first_session_of_an_item_new_to_a_store_with_history_counts(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1)
    game(factory, 2)
    steam_item(factory, pid, "10", 1)
    steam_item(factory, pid, "20", 2)
    record(factory, pid, [("10", 1, 600)], at(5))  # the store's history begins: baseline
    record(factory, pid, [("10", 1, 660), ("20", 2, 300)], at(3))  # a new purchase, 300 min already played
    record(factory, pid, [("20", 2, 360)], at(2))
    assert snaps(factory, pid) == [("10", 600), ("10", 660), ("20", 0), ("20", 300), ("20", 360)]
    body = get_activity(client, h, 30).json()
    assert body["total_minutes"] == 60 + 300 + 60
    assert {g["igdb_id"]: g["minutes"] for g in body["games"]} == {1: 60, 2: 360}


def test_items_present_at_the_first_sync_and_unplayed_new_items_get_no_zero_row(factory):
    pid = new_profile_id(factory)
    record(factory, pid, [("10", 1, 600), ("11", 1, 5)], at(5))
    assert snaps(factory, pid) == [("10", 600), ("11", 5)]  # baselines only
    record(factory, pid, [("12", 1, 0)], at(4))  # new but never played
    assert snaps(factory, pid) == [("10", 600), ("11", 5), ("12", 0)]


def test_dip_and_recovery_counts_once(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    for days_ago, minutes in [(5, 6000), (4, 0), (3, 6000)]:
        record(factory, pid, [("10", 1, minutes)], at(days_ago))
    assert get_activity(client, h, 30).json()["total_minutes"] == 0
    record(factory, pid, [("10", 1, 6030)], at(2))
    assert get_activity(client, h, 30).json()["total_minutes"] == 30


def test_high_water_mark_carries_over_from_before_the_window(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    record(factory, pid, [("10", 1, 500)], at(20))
    record(factory, pid, [("10", 1, 100)], at(12))  # dip, before the 7-day window
    record(factory, pid, [("10", 1, 530)], at(2))
    assert get_activity(client, h, 7).json()["total_minutes"] == 30


def test_removed_item_history_is_still_attributed_to_its_game(client, factory, frozen):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    record(factory, pid, [("10", 1, 100)], at(5))
    record(factory, pid, [("10", 1, 160)], at(4))
    with factory() as db:
        db.delete(db.get(SteamLibraryItem, (pid, "10")))
        db.commit()
    body = get_activity(client, h, 30).json()
    assert body["total_minutes"] == 60
    assert [(g["igdb_id"], g["minutes"]) for g in body["games"]] == [(1, 60)]
    history = client.get("/api/v1/games/1/activity", headers=h).json()["playtime_history"]
    assert [p["minutes"] for p in history] == [100, 160]


def test_game_history_has_no_fake_climb_when_a_second_store_joins(client, factory):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id="concept:1", source_title="x", igdb_id=1))
        db.commit()
    record(factory, pid, [("10", 1, 600)], at(5))
    record(factory, pid, [("10", 1, 620)], at(4))
    record(factory, pid, [("concept:1", 1, 300)], at(3), store="psn")  # PlayStation history begins here
    record(factory, pid, [("10", 1, 640)], at(2))
    history = client.get("/api/v1/games/1/activity", headers=h).json()["playtime_history"]
    assert [p["minutes"] for p in history] == [920, 940]


def test_game_history_has_one_point_per_capture_time(client, factory):
    pid, h = new_profile(client)
    game(factory, 1)
    steam_item(factory, pid, "10", 1)
    steam_item(factory, pid, "11", 1)
    record(factory, pid, [("10", 1, 100), ("11", 1, 50)], at(3))
    record(factory, pid, [("10", 1, 110), ("11", 1, 70)], at(2))
    history = client.get("/api/v1/games/1/activity", headers=h).json()["playtime_history"]
    assert [p["minutes"] for p in history] == [150, 180]


# ---------------------------------------------------------------------------------------------------
# cleanup and migration


def test_deleting_a_profile_removes_its_snapshots(client, factory):
    a, _ = new_profile(client, "Alice")
    b, _ = new_profile(client, "Bob")
    record(factory, a, [("10", None, 5)], at(1))
    record(factory, b, [("10", None, 5)], at(1))
    assert client.delete(f"/api/v1/profiles/{a}").status_code == 204
    with factory() as db:
        assert [r.profile_id for r in db.scalars(select(PlaytimeSnapshot))] == [b]


def test_migration_0013_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0012_time_to_beat")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        table = "playtime_snapshots"
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns(table)},
            sorted((i["name"], tuple(i["column_names"])) for i in insp.get_indexes(table)),
            insp.get_pk_constraint(table)["constrained_columns"],
            [
                (f["constrained_columns"], f["referred_table"], f["options"].get("ondelete"))
                for f in insp.get_foreign_keys(table)
            ],
        )

    assert shape(migrated) == shape(fresh)
    with sqlite3.connect(db_file) as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO playtime_snapshots (profile_id,store,item_key,captured_at,playtime_minutes)"
            " VALUES (1,'steam','10','2026-01-01',5)"
        )
        con.execute("DELETE FROM profiles")
        assert con.execute("SELECT COUNT(*) FROM playtime_snapshots").fetchone() == (0,)
    alembic("downgrade", "0012_time_to_beat")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='playtime_snapshots'").fetchone()
