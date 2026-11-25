# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""Steam achievement progress: fetching, storage, Completed placement, API output and the migration."""

import sqlite3
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine, inspect, select

from app import igdb as igdb_module
from app import steam
from app.database import Base
from app.models import BoardCard, BoardColumn, IGDBGame, Profile, SteamLibraryItem, SyncRun
from tests.test_mvp import client, seed_board, session_factory  # noqa: F401  (fixtures)

BACKEND = Path(__file__).resolve().parents[1]
CREDS = {"api_key": "x", "steam_id": "1"}


def achievement_list(earned, total):
    return [
        {"apiname": f"A{i}", "achieved": int(i < earned), "unlocktime": 1700000000 + i if i < earned else 0}
        for i in range(total)
    ]


def reply(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://steam.test"))


def stats(earned, total):
    return reply(200, {"playerstats": {"success": True, "achievements": achievement_list(earned, total)}})


NO_STATS = reply(400, {"playerstats": {"error": "Requested app has no stats", "success": False}})
PRIVATE = reply(200, {"playerstats": {"error": "Profile is not public", "success": False}})


@pytest.fixture
def api(monkeypatch):
    """Maps app id to a response (or exception); records the app ids that were requested."""
    responses, calls = {}, []
    responses["schema_calls"] = []

    def fake_get(url, params=None, **_):
        if "GetSchemaForGame" in url or "GetGlobalAchievementPercentages" in url:
            responses["schema_calls"].append(url.rsplit("/", 3)[-3])
            if "GetSchemaForGame" in url:
                names = [{"name": f"A{i}", "displayName": f"Achievement {i}"} for i in range(12)]
                return reply(200, {"game": {"availableGameStats": {"achievements": names}}})
            return reply(200, {})
        assert "GetPlayerAchievements" in url
        calls.append(params["appid"])
        result = responses[params["appid"]]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(steam.httpx, "get", fake_get)
    monkeypatch.setattr(steam, "credentials_for", lambda *_: CREDS)
    responses["calls"] = calls
    return responses


def fetch(api_, app_id):
    return steam.summarize_achievements(steam.fetch_player_achievements(CREDS, app_id))


def test_counts_earned_and_total_with_last_unlock(api):
    api["1"] = stats(3, 10)
    earned, total, last = fetch(api, "1")
    assert (earned, total) == (3, 10)
    assert last is not None and int(last.timestamp()) == 1700000002


def test_no_stats_and_empty_lists_mean_no_achievements(api):
    api["1"] = NO_STATS
    api["2"] = reply(200, {"playerstats": {"success": True}})
    api["3"] = reply(400, {})
    assert fetch(api, "1") is None and fetch(api, "2") is None and fetch(api, "3") is None


def test_private_and_failing_responses_raise(api):
    api["1"] = PRIVATE
    api["2"] = reply(403, {})
    api["3"] = reply(500, {})
    api["4"] = httpx.ConnectError("down")
    for app_id in "123":
        with pytest.raises(steam.SteamError):
            fetch(api, app_id)
    with pytest.raises(steam.SteamError, match="Could not reach"):
        fetch(api, "4")
    assert "private" in str(pytest.raises(steam.SteamError, fetch, api, "1").value)


def run_sync(factory, monkeypatch, owned, existing=(), igdb=None):
    """Run a Steam sync for a fresh profile; returns (profile id, run summary)."""
    with factory() as db:
        user = Profile(name="Me", name_key="me")
        db.add(user)
        db.flush()
        uid = user.id
        db.add_all(
            [
                BoardColumn(profile_id=uid, name="Owned", position=1024),
                BoardColumn(profile_id=uid, name="Completed", position=2048),
            ]
        )
        for row in existing:
            db.add(SteamLibraryItem(profile_id=uid, raw_data={}, **row))
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        run_id = run.id
        monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (owned, len(owned)))
        igdb = igdb or {}
        monkeypatch.setattr(
            igdb_module, "external_game_map", lambda _db, _p, ids, _source: {a: igdb[a] for a in ids if a in igdb}
        )
        monkeypatch.setattr(
            igdb_module,
            "get_games_by_ids",
            lambda *_: [{"id": i, "name": f"Game {i}", "game_type": 0} for i in set(igdb.values())],
        )
        steam.run_sync(db, run_id)
        db.expire_all()
        run = db.get(SyncRun, run_id)
        assert run.status == "completed", run.error_message
        return uid, run.summary


def column_of(db, uid, igdb_id):
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == uid, BoardCard.igdb_id == igdb_id))
    return db.get(BoardColumn, card.column_id).name if card else None


def test_sync_stores_progress_and_places_new_games(session_factory, api, monkeypatch):
    api.update({"10": stats(5, 10), "20": stats(4, 4), "30": NO_STATS})
    owned = [
        {"appid": "10", "name": "Half", "playtime_forever": 60},
        {"appid": "20", "name": "Perfect", "playtime_forever": 120},
        {"appid": "30", "name": "Plain", "playtime_forever": 30},
        {"appid": "40", "name": "Never played", "playtime_forever": 0},
    ]
    uid, summary = run_sync(session_factory, monkeypatch, owned, igdb={"10": 910, "20": 920, "30": 930, "40": 940})
    assert sorted(api["calls"]) == ["10", "20", "30"]  # unplayed games are not asked about
    assert summary["achievements_checked"] == 3 and summary["skipped_sources"] == []
    with session_factory() as db:
        half = db.get(SteamLibraryItem, (uid, "10"))
        assert (half.achievements_earned, half.achievements_total) == (5, 10)
        assert half.last_achievement_at is not None
        plain = db.get(SteamLibraryItem, (uid, "30"))
        assert plain.achievements_total is None and plain.achievements_playtime == 30
        assert db.get(SteamLibraryItem, (uid, "40")).achievements_playtime is None
        assert column_of(db, uid, 910) == "Owned"
        assert column_of(db, uid, 920) == "Completed"  # 100% goes straight to Completed
        assert column_of(db, uid, 930) == "Owned"


def test_existing_cards_stay_and_unchanged_playtime_is_not_fetched_again(session_factory, api, monkeypatch):
    api["20"] = stats(4, 4)
    existing = [
        {
            "app_id": "20",
            "source_title": "Perfect",
            "playtime_forever": 120,
            "achievements_playtime": 120,
            "achievements_earned": 4,
            "achievements_total": 4,
        },
    ]
    owned = [{"appid": "20", "name": "Perfect", "playtime_forever": 120}]
    uid, summary = run_sync(session_factory, monkeypatch, owned, existing=existing)
    assert api["calls"] == [] and summary["achievements_checked"] == 0
    with session_factory() as db:
        assert db.get(SteamLibraryItem, (uid, "20")).achievements_total == 4


def test_a_game_already_in_the_library_is_not_moved(session_factory, api, monkeypatch):
    api["20"] = stats(4, 4)
    with session_factory() as db:
        db.add(IGDBGame(igdb_id=920, name="Game 920", raw_data={"game_type": 0}))
        db.commit()
    # The card is created in Owned by a first sync without achievements, then achievements arrive.
    api["20"] = stats(1, 4)
    uid, _ = run_sync(
        session_factory, monkeypatch, [{"appid": "20", "name": "Perfect", "playtime_forever": 60}], igdb={"20": 920}
    )
    api["20"] = stats(4, 4)
    with session_factory() as db:
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        monkeypatch.setattr(
            steam, "_fetch_owned", lambda *_: ([{"appid": "20", "name": "Perfect", "playtime_forever": 90}], 1)
        )
        steam.run_sync(db, run.id)
        db.expire_all()
        assert db.get(SteamLibraryItem, (uid, "20")).achievements_earned == 4
        assert column_of(db, uid, 920) == "Owned"


def test_a_private_game_stops_the_checks_and_retries_next_sync(session_factory, api, monkeypatch):
    api.update({"10": stats(2, 4), "20": PRIVATE, "30": stats(4, 4)})
    owned = [
        {"appid": "10", "name": "A", "playtime_forever": 90, "rtime_last_played": 300},
        {"appid": "20", "name": "B", "playtime_forever": 60, "rtime_last_played": 200},
        {"appid": "30", "name": "C", "playtime_forever": 30, "rtime_last_played": 100},
    ]
    uid, summary = run_sync(session_factory, monkeypatch, owned, igdb={"10": 910, "20": 920})
    assert api["calls"] == ["10", "20"]  # the first private answer stops the pass
    assert [s["source"] for s in summary["skipped_sources"]] == ["achievements"]
    assert "private" in summary["skipped_sources"][0]["error"]
    assert summary["achievements_failed"] == 1 and summary["achievements_checked"] == 1
    with session_factory() as db:
        assert db.get(SteamLibraryItem, (uid, "10")).achievements_total == 4  # checked before the failure
        for app_id in ("20", "30"):  # the failing game is retried next sync, the one behind it was never asked
            row = db.get(SteamLibraryItem, (uid, app_id))
            assert row.achievements_total is None and row.achievements_playtime is None


def test_three_failures_in_a_row_stop_the_checks(session_factory, api, monkeypatch):
    api.update({a: reply(500, {}) for a in ("10", "20", "30", "40")})
    owned = [
        {"appid": a, "name": a, "playtime_forever": 60, "rtime_last_played": 400 - int(a)}
        for a in ("10", "20", "30", "40")
    ]
    uid, summary = run_sync(session_factory, monkeypatch, owned)
    assert api["calls"] == ["10", "20", "30"] and summary["achievements_failed"] == 3
    with session_factory() as db:
        assert all(db.get(SteamLibraryItem, (uid, a)).achievements_playtime is None for a in ("10", "20", "30"))


def test_a_failing_game_is_not_retried_until_its_playtime_changes(session_factory, api, monkeypatch):
    api.update({"10": reply(500, {}), "20": stats(2, 4)})
    existing = [{"app_id": "10", "source_title": "A", "playtime_forever": 90}]
    owned = [
        {"appid": "10", "name": "A", "playtime_forever": 90},
        {"appid": "20", "name": "B", "playtime_forever": 60},
    ]
    run_sync(session_factory, monkeypatch, owned, existing=existing)
    assert sorted(api["calls"]) == ["10", "20"]
    api["calls"].clear()
    # Same library again for the same profile: the failing game stays quiet, the checked one too.
    with session_factory() as db:
        uid = db.scalar(select(Profile.id))
        rows = steam._store_source_rows(db, uid, owned)
        assert rows and db.get(SteamLibraryItem, (uid, "10")).achievements_playtime == 90
        counts = {"achievements_checked": 0, "achievements_failed": 0}
        assert steam._sync_achievements(db, uid, CREDS, counts) is None
        assert api["calls"] == [] and counts == {"achievements_checked": 0, "achievements_failed": 0}
        db.get(SteamLibraryItem, (uid, "10")).playtime_forever = 120
        db.commit()
        steam._sync_achievements(db, uid, CREDS, counts)
        assert api["calls"] == ["10"]


def test_three_failures_in_a_row_stop_the_checks_and_leave_them_for_next_time(session_factory, api, monkeypatch):
    api.update({str(i): reply(500, {}) for i in (1, 2, 3, 4)})
    owned = [{"appid": str(i), "name": f"G{i}", "playtime_forever": 60} for i in (1, 2, 3, 4)]
    uid, summary = run_sync(session_factory, monkeypatch, owned)
    assert api["calls"] == ["1", "2", "3"]
    assert summary["skipped_sources"][0]["source"] == "achievements"
    with session_factory() as db:
        assert all(db.get(SteamLibraryItem, (uid, str(i))).achievements_playtime is None for i in (1, 2, 3, 4))


def test_resync_keeps_a_classification_the_user_changed(session_factory, monkeypatch):
    with session_factory() as db:
        user = Profile(name="Me", name_key="me")
        db.add(user)
        db.commit()
        apps = [{"appid": "1", "name": "Some Tool"}, {"appid": "2", "name": "Game Soundtrack"}]
        steam._store_source_rows(db, user.id, apps)
        assert db.get(SteamLibraryItem, (user.id, "1")).app_type == "game"
        assert db.get(SteamLibraryItem, (user.id, "2")).app_type == "other"  # derived for a new row
        db.get(SteamLibraryItem, (user.id, "1")).app_type = "other"  # "Not a game / hide"
        db.get(SteamLibraryItem, (user.id, "2")).app_type = "game"  # "this is a game"
        db.commit()
        steam._store_source_rows(db, user.id, apps)
        db.commit()
        assert db.get(SteamLibraryItem, (user.id, "1")).app_type == "other"
        assert db.get(SteamLibraryItem, (user.id, "2")).app_type == "game"


def test_one_failing_game_keeps_its_old_values_and_the_rest_continue(session_factory, api, monkeypatch):
    api.update({"10": reply(500, {}), "20": stats(2, 4)})
    existing = [
        {
            "app_id": "10",
            "source_title": "A",
            "achievements_earned": 1,
            "achievements_total": 5,
            "achievements_playtime": 10,
        }
    ]
    owned = [
        {"appid": "10", "name": "A", "playtime_forever": 90},
        {"appid": "20", "name": "B", "playtime_forever": 60},
    ]
    uid, summary = run_sync(session_factory, monkeypatch, owned, existing=existing)
    assert sorted(api["calls"]) == ["10", "20"] and summary["skipped_sources"] == []
    with session_factory() as db:
        assert db.get(SteamLibraryItem, (uid, "10")).achievements_total == 5
        assert db.get(SteamLibraryItem, (uid, "20")).achievements_earned == 2


def test_api_exposes_progress_like_trophies(client, session_factory, monkeypatch):  # noqa: F811
    seed_board(session_factory, client)
    with session_factory() as db:
        uid = db.scalar(select(Profile.id))
        db.add_all(
            [
                SteamLibraryItem(
                    profile_id=uid,
                    app_id="1",
                    source_title="Alpha",
                    igdb_id=101,
                    playtime_forever=60,
                    achievements_earned=5,
                    achievements_total=10,
                    raw_data={},
                ),
                SteamLibraryItem(
                    profile_id=uid,
                    app_id="2",
                    source_title="Beta",
                    igdb_id=102,
                    playtime_forever=60,
                    achievements_earned=7,
                    achievements_total=7,
                    raw_data={},
                ),
                SteamLibraryItem(
                    profile_id=uid, app_id="3", source_title="Gamma", igdb_id=103, playtime_forever=60, raw_data={}
                ),
            ]
        )
        db.commit()
    cards = {c["igdb_id"]: c for col in client.get("/api/v1/board").json()["columns"] for c in col["cards"]}
    half, perfect, none = (cards[i]["stores"][0] for i in (101, 102, 103))
    assert (half["trophy_progress"], half["perfect"], half["achievements_earned"], half["achievements_total"]) == (
        50,
        False,
        5,
        10,
    )
    assert (perfect["trophy_progress"], perfect["perfect"], perfect["platinum"]) == (100, True, False)
    assert none["trophy_progress"] is None and none["perfect"] is False
    detail = client.get("/api/v1/games/102").json()["stores"][0]
    assert detail["achievements_total"] == 7 and detail["perfect"] is True


def test_migration_0007_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0006_psn_sources_trophies")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO steam_library_items (profile_id,app_id,source_title,app_type,raw_data,first_seen_at,"
            "last_seen_at,updated_at) VALUES (1,'7','X','game','{}','2026-01-01','2026-01-01','2026-01-01')"
        )
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns("steam_library_items")},
            sorted(i["name"] for i in insp.get_indexes("steam_library_items")),
        )

    assert shape(migrated) == shape(fresh)
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT achievements_total FROM steam_library_items").fetchone() == (None,)
    alembic("downgrade", "0006_psn_sources_trophies")
