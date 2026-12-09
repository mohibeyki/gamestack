"""Steam achievement progress: fetching, storage, Completed placement, and API output."""

import httpx
import pytest
from sqlalchemy import select

from app import igdb as igdb_module
from app import runs, steam
from app.models import BoardCard, BoardColumn, IGDBGame, Profile, SteamLibraryItem, SyncRun
from tests.helpers import seed_board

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
        user = Profile()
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
            igdb_module, "external_game_map", lambda _db, ids, _source: {a: igdb[a] for a in ids if a in igdb}
        )
        monkeypatch.setattr(
            igdb_module,
            "get_games_by_ids",
            lambda *_: [{"id": i, "name": f"Game {i}", "game_type": 0} for i in set(igdb.values())],
        )
        runs.run_sync(db, run_id)
        db.expire_all()
        run = db.get(SyncRun, run_id)
        assert run.status == "completed", run.error_message
        return uid, run.summary


def sync_again(factory, monkeypatch, uid, owned):
    """Another Steam sync for the profile that `run_sync` created."""
    with factory() as db:
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (owned, len(owned)))
        runs.run_sync(db, run.id)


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
    with session_factory() as db:
        db.add(IGDBGame(igdb_id=920, name="Game 920", raw_data={"game_type": 0}))
        db.commit()
    # The card is created in Owned by a first sync without achievements, then achievements arrive.
    api["20"] = stats(1, 4)
    uid, _ = run_sync(
        session_factory, monkeypatch, [{"appid": "20", "name": "Perfect", "playtime_forever": 60}], igdb={"20": 920}
    )
    api["20"] = stats(4, 4)
    sync_again(session_factory, monkeypatch, uid, [{"appid": "20", "name": "Perfect", "playtime_forever": 90}])
    with session_factory() as db:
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
    assert summary["skipped_sources"][0]["source"] == "achievements"
    with session_factory() as db:  # all four are left for the next sync
        assert all(db.get(SteamLibraryItem, (uid, a)).achievements_playtime is None for a in ("10", "20", "30", "40"))


def test_resync_keeps_a_classification_the_user_changed(session_factory, monkeypatch):
    with session_factory() as db:
        user = Profile()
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
        assert db.get(SteamLibraryItem, (uid, "10")).achievements_playtime == 90  # the failure is remembered
    api["calls"].clear()
    sync_again(session_factory, monkeypatch, uid, owned)
    assert api["calls"] == []  # the failing game stays quiet until its playtime changes, and so does the checked one
    sync_again(session_factory, monkeypatch, uid, [{**owned[0], "playtime_forever": 120}, owned[1]])
    assert api["calls"] == ["10"]


def test_api_exposes_progress_like_trophies(client, session_factory, monkeypatch):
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


# ---------------------------------------------------------------------------------------------------
# "no achievements" is recorded only on Steam's definitive answer


def flags(session_factory, uid, *apps):
    with session_factory() as db:
        return {a: db.get(SteamLibraryItem, (uid, a)).no_achievements for a in apps}


def test_definitive_none_is_recorded_and_nothing_else_is(session_factory, api, monkeypatch):
    api.update(
        {
            "10": NO_STATS,  # "Requested app has no stats"
            "20": reply(200, {"playerstats": {"success": True}}),  # a successful answer without achievements
            "30": reply(400, {}),  # unclear
            "40": stats(1, 2),
            "50": reply(500, {}),  # failed
        }
    )
    owned = [
        {"appid": a, "name": a, "playtime_forever": 60, "rtime_last_played": 900 - int(a)}
        for a in ("10", "20", "30", "40", "50", "60")
    ]
    api["60"] = reply(500, {})
    uid, _ = run_sync(session_factory, monkeypatch, owned)
    assert flags(session_factory, uid, "10", "20", "30", "40", "50", "60") == {
        "10": True, "20": True, "30": False, "40": False, "50": False, "60": False,
    }  # fmt: skip


def test_a_private_profile_never_counts_as_none(session_factory, api, monkeypatch):
    api.update({"10": PRIVATE, "20": NO_STATS})
    owned = [{"appid": a, "name": a, "playtime_forever": 60, "rtime_last_played": 900 - int(a)} for a in ("10", "20")]
    uid, summary = run_sync(session_factory, monkeypatch, owned)
    assert "private" in summary["skipped_sources"][0]["error"]
    assert flags(session_factory, uid, "10", "20") == {"10": False, "20": False}  # the pass ended at the private answer


def test_unplayed_games_are_not_asked_so_they_are_not_flagged(session_factory, api, monkeypatch):
    uid, _ = run_sync(session_factory, monkeypatch, [{"appid": "10", "name": "A", "playtime_forever": 0}])
    assert api["calls"] == [] and flags(session_factory, uid, "10") == {"10": False}


def test_the_flag_is_cleared_when_achievements_appear_and_kept_through_a_failure(session_factory, api, monkeypatch):
    api["10"] = NO_STATS
    owned = [{"appid": "10", "name": "A", "playtime_forever": 60}]
    uid, _ = run_sync(session_factory, monkeypatch, owned)
    assert flags(session_factory, uid, "10") == {"10": True}
    api["10"] = reply(500, {})  # the next check fails: the earlier answer stays
    sync_again(session_factory, monkeypatch, uid, [{"appid": "10", "name": "A", "playtime_forever": 90}])
    assert flags(session_factory, uid, "10") == {"10": True}
    api["10"] = stats(1, 3)  # the developer added achievements
    sync_again(session_factory, monkeypatch, uid, [{"appid": "10", "name": "A", "playtime_forever": 120}])
    assert flags(session_factory, uid, "10") == {"10": False}
