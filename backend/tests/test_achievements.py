# ruff: noqa: F811  (pytest fixtures shared from test_psn are re-declared as test arguments)
"""Per-achievement data: Steam and PlayStation syncs, schema caching, the API, stats, export and the migration."""

import sqlite3
import subprocess
import sys
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import create_engine, inspect, select

from app import igdb as igdb_module
from app import psn, steam
from app.achievements import aware
from app.database import Base
from app.models import (
    Achievement,
    BoardCard,
    BoardColumn,
    IGDBGame,
    Profile,
    PSNLibraryItem,
    SteamAppSchema,
    SteamLibraryItem,
    SteamSchemaFailure,
    SyncRun,
    utcnow,
)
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
from tests.test_psn_sources import trophy

CREDS = {"api_key": "x", "steam_id": "1"}


def reply(body, status=200):
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://steam.test"))


class FakeSteam:
    """Stands in for httpx.get: per app id the player's list, the schema and the global percentages."""

    def __init__(self):
        self.player: dict[str, list[dict]] = {}
        self.schema: dict[str, list[dict]] = {}
        self.percents: dict[str, list[dict]] = {}
        self.schema_fails: set[str] = set()
        self.percent_fails: set[str] = set()
        self.calls: list[tuple[str, str]] = []

    def __call__(self, url, params=None, **_):
        if "GetPlayerAchievements" in url:
            app = params["appid"]
            self.calls.append(("player", app))
            return reply({"playerstats": {"success": True, "achievements": self.player[app]}})
        if "GetSchemaForGame" in url:
            app = params["appid"]
            self.calls.append(("schema", app))
            if app in self.schema_fails:
                return reply({}, 500)
            return reply({"game": {"availableGameStats": {"achievements": self.schema.get(app, [])}}})
        if "GetGlobalAchievementPercentagesForApp" in url:
            app = params["gameid"]
            self.calls.append(("percents", app))
            if app in self.percent_fails:
                return reply({}, 403)
            return reply({"achievementpercentages": {"achievements": self.percents.get(app, [])}})
        raise AssertionError(f"unexpected request {url}")

    def count(self, kind):
        return len([c for c in self.calls if c[0] == kind])


@pytest.fixture
def steam_fake(monkeypatch):
    f = FakeSteam()
    monkeypatch.setattr(steam.httpx, "get", f)
    monkeypatch.setattr(steam, "credentials_for", lambda *_: CREDS)
    return f


def definition(name, display, *, hidden=0, description="Do the thing"):
    return {
        "name": name,
        "displayName": display,
        "hidden": hidden,
        "description": description,
        "icon": f"https://cdn.steamstatic.com/{name}.jpg",
        "icongray": f"https://cdn.steamstatic.com/{name}_gray.jpg",
    }


def define(f, app="10"):
    f.schema[app] = [
        definition("A", "First Steps"),
        definition("B", "Rare One", hidden=1, description=""),
        definition("C", "Common One"),
        definition("D", "Secret Locked", hidden=1, description=""),
    ]
    f.percents[app] = [
        {"name": "A", "percent": "80.5"},
        {"name": "B", "percent": 1.234},
        {"name": "C", "percent": 40},
        {"name": "D", "percent": 5},
    ]
    f.player[app] = [
        {"apiname": "A", "achieved": 1, "unlocktime": 1700000100},
        {"apiname": "B", "achieved": 1, "unlocktime": 1700000500},
        {"apiname": "C", "achieved": 0, "unlocktime": 0},
        {"apiname": "D", "achieved": 0, "unlocktime": 0},
    ]


def steam_sync(factory, pid, owned, monkeypatch, igdb=None):
    igdb = igdb or {}
    monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (owned, len(owned)))
    monkeypatch.setattr(
        igdb_module, "external_game_map", lambda _db, _p, ids, _source: {a: igdb[a] for a in ids if a in igdb}
    )
    monkeypatch.setattr(
        igdb_module,
        "get_games_by_ids",
        lambda *_: [{"id": i, "name": f"Game {i}", "game_type": 0} for i in set(igdb.values())],
    )
    with factory() as db:
        if not db.scalar(select(BoardColumn).where(BoardColumn.profile_id == pid)):
            db.add_all(
                [
                    BoardColumn(profile_id=pid, name="Owned", position=1),
                    BoardColumn(profile_id=pid, name="Completed", position=2),
                ]
            )
        run = SyncRun(profile_id=pid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        steam.run_sync(db, run.id)
        db.expire_all()
        run = db.get(SyncRun, run.id)
        assert run.status == "completed", run.error_message
        return run.summary


def clear_backoff(factory):
    with factory() as db:
        for failure in db.scalars(select(SteamSchemaFailure)):
            failure.retry_at = utcnow() - timedelta(minutes=1)
        db.commit()


def lists(factory, pid, store="steam"):
    """The (item key, list key) pairs that have stored achievements."""
    with factory() as db:
        return {
            (r.item_key, r.game_key)
            for r in db.scalars(select(Achievement).where(Achievement.profile_id == pid, Achievement.store == store))
        }


def owned(app="10", minutes=60):
    return [{"appid": app, "name": "Hades", "playtime_forever": minutes}]


def rows(factory, pid, store="steam"):
    with factory() as db:
        return {
            r.achievement_id: r
            for r in db.scalars(select(Achievement).where(Achievement.profile_id == pid, Achievement.store == store))
        }


# ---------------------------------------------------------------------------------------------------
# Steam sync


def test_steam_sync_stores_definitions_rarity_hidden_and_unlock_times(client, factory, steam_fake, monkeypatch):
    pid, h = new_profile(client)
    define(steam_fake)
    summary = steam_sync(factory, pid, owned(), monkeypatch, igdb={"10": 500})
    assert summary["achievements_checked"] == 1 and summary["skipped_sources"] == []
    got = rows(factory, pid)
    assert set(got) == {"A", "B", "C", "D"}
    assert got["A"].name == "First Steps" and got["A"].rarity == 80.5 and got["A"].earned
    assert int(aware(got["A"].earned_at).timestamp()) == 1700000100
    assert got["B"].hidden and got["B"].rarity == 1.2 and got["B"].description is None
    assert got["C"].icon_url.endswith("C.jpg") and got["C"].icon_locked_url.endswith("C_gray.jpg")
    assert not got["C"].earned and got["C"].earned_at is None
    assert steam_fake.count("schema") == 1 and steam_fake.count("percents") == 1


def test_schema_is_cached_across_profiles_and_playtime_changes(client, factory, steam_fake, monkeypatch):
    one, _ = new_profile(client, "One")
    two, _ = new_profile(client, "Two")
    define(steam_fake)
    steam_sync(factory, one, owned(minutes=60), monkeypatch, igdb={"10": 500})
    steam_sync(factory, two, owned(minutes=90), monkeypatch, igdb={"10": 500})
    assert steam_fake.count("schema") == 1 and steam_fake.count("player") == 2  # the second profile reused it
    assert set(rows(factory, two)) == {"A", "B", "C", "D"}
    # An unlock changes the player's state only; the cached definitions are reused.
    steam_fake.player["10"][2] = {"apiname": "C", "achieved": 1, "unlocktime": 1700009999}
    steam_sync(factory, one, owned(minutes=120), monkeypatch, igdb={"10": 500})
    assert steam_fake.count("schema") == 1
    assert rows(factory, one)["C"].earned and not rows(factory, two)["C"].earned
    # Unchanged playtime: no request at all.
    before = len(steam_fake.calls)
    steam_sync(factory, one, owned(minutes=120), monkeypatch, igdb={"10": 500})
    assert len(steam_fake.calls) == before


def test_a_schema_older_than_thirty_days_is_fetched_again(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_sync(factory, pid, owned(minutes=60), monkeypatch)
    with factory() as db:
        db.get(SteamAppSchema, "10").fetched_at = utcnow() - timedelta(days=31)
        db.commit()
    steam_fake.percents["10"][0]["percent"] = 70
    steam_sync(factory, pid, owned(minutes=61), monkeypatch)
    assert steam_fake.count("schema") == 2 and rows(factory, pid)["A"].rarity == 70.0


def test_failed_definitions_keep_the_progress_and_retry_next_sync(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_fake.schema_fails.add("10")
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert summary["achievement_details_failed"] == 1
    assert [s["source"] for s in summary["skipped_sources"]] == ["achievement details"]
    with factory() as db:
        item = db.get(SteamLibraryItem, (pid, "10"))
        assert (item.achievements_earned, item.achievements_total) == (2, 4)  # aggregate still stored
        assert item.achievements_playtime is None  # so the next sync looks again
    assert rows(factory, pid) == {}
    steam_fake.schema_fails.clear()
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert steam_fake.count("schema") == 1  # backing off: the failed app is not asked again right away
    clear_backoff(factory)
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert summary["skipped_sources"] == [] and len(rows(factory, pid)) == 4


def test_missing_global_percentages_only_leave_rarity_empty(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_fake.percent_fails.add("10")
    steam_sync(factory, pid, owned(), monkeypatch)
    got = rows(factory, pid)
    assert got["A"].name == "First Steps" and got["A"].rarity is None


def test_schema_requests_per_sync_are_bounded(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    monkeypatch.setattr(steam, "SCHEMA_CALL_LIMIT", 1)
    for app in ("10", "20"):
        define(steam_fake, app)
    both = [{"appid": "10", "name": "A", "playtime_forever": 60}, {"appid": "20", "name": "B", "playtime_forever": 50}]
    steam_sync(factory, pid, both, monkeypatch)
    assert steam_fake.count("schema") == 1 and len(rows(factory, pid)) == 4  # one game got its details
    steam_sync(factory, pid, both, monkeypatch)
    assert steam_fake.count("schema") == 2  # the other follows on the next sync
    with factory() as db:
        assert {r.item_key for r in db.scalars(select(Achievement))} == {"10", "20"}


def test_a_game_that_loses_its_achievements_or_is_removed_drops_the_rows(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_sync(factory, pid, owned(), monkeypatch)
    assert rows(factory, pid)
    steam_sync(factory, pid, [{"appid": "99", "name": "Other", "playtime_forever": 0}], monkeypatch)
    assert rows(factory, pid) == {}


# ---------------------------------------------------------------------------------------------------
# PlayStation sync


def trophy_defs(prefix="T"):
    return [
        {"trophyId": 0, "trophyHidden": False, "trophyType": "platinum", "trophyName": "All of it", "trophyDetail": "Get all",
         "trophyIconUrl": "https://psnobj.prod.dl.playstation.net/p.png", "trophyGroupId": "default", "trophyEarnedRate": "3.4"},
        {"trophyId": 1, "trophyHidden": True, "trophyType": "gold", "trophyName": "Secret Gold", "trophyDetail": "Shh",
         "trophyIconUrl": "https://psnobj.prod.dl.playstation.net/g.png", "trophyGroupId": "default", "trophyEarnedRate": "12.0"},
        {"trophyId": 2, "trophyHidden": False, "trophyType": "bronze", "trophyName": "First", "trophyDetail": "Begin",
         "trophyIconUrl": "https://psnobj.prod.dl.playstation.net/b.png", "trophyGroupId": "001", "trophyEarnedRate": "90.5"},
    ]  # fmt: skip


def trophy_state(*earned):
    return [
        {
            "trophyId": i,
            "earned": i in earned,
            **({"earnedDateTime": f"2024-0{i + 3}-01T10:00:00Z"} if i in earned else {}),
        }
        for i in range(3)
    ]


def trophy_calls(fake):
    return [c for c in fake.calls if "/npCommunicationIds/" in c[1]]


def psn_setup(client, factory, fake, monkeypatch, progress=40):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {"Game One": 700})
    fake.titles = [
        {"titleId": "PPSA1", "name": "Game One", "category": "ps5_native_game", "playDuration": "PT2H", "concept": {"id": 1},
         "playCount": 1, "firstPlayedDateTime": "2024-01-01T10:00:00Z", "lastPlayedDateTime": "2024-02-01T10:00:00Z"}
    ]  # fmt: skip
    fake.links = {"PPSA1": ["NPWR1_00"]}
    fake.trophies = [trophy("NPWR1_00", "Game One", platform="PS5", progress=progress)]
    fake.trophy_lists = {"NPWR1_00": (trophy_defs(), trophy_state(0, 2))}
    return pid, h


def test_psn_sync_stores_trophies_with_type_rarity_and_hidden(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["achievements_checked"] == 1
    got = rows(factory, pid, "psn")
    assert set(got) == {"0", "1", "2"}
    assert got["0"].trophy_type == "platinum" and got["0"].earned and got["0"].rarity == 3.4
    assert got["1"].hidden and not got["1"].earned and got["1"].trophy_type == "gold"
    assert got["2"].group_id == "001" and got["2"].earned_at.month == 5
    assert got["0"].icon_url.startswith("https://psnobj.prod.dl.playstation.net/")
    calls = trophy_calls(fake)
    assert len(calls) == 2 and all(c[2]["params"]["npServiceName"] == "trophy2" for c in calls)
    assert any("/users/me/npCommunicationIds/NPWR1_00/trophyGroups/all/trophies" in c[1] for c in calls)


def test_old_consoles_use_the_trophy_service_name(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophies = [trophy("NPWR1_00", "Game One", platform="PS4", progress=40)]
    run_sync(client, factory, h)
    assert {c[2]["params"]["npServiceName"] for c in trophy_calls(fake)} == {"trophy"}


def test_unchanged_trophy_lists_are_not_fetched_again(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    run_sync(client, factory, h)
    assert len(trophy_calls(fake)) == 2
    run_sync(client, factory, h)
    assert len(trophy_calls(fake)) == 2
    # An earned trophy changes progress and the marker.
    fake.trophies = [trophy("NPWR1_00", "Game One", platform="PS5", progress=70, last="2024-07-01T00:00:00Z")]
    fake.trophy_lists = {"NPWR1_00": (trophy_defs(), trophy_state(0, 1, 2))}
    run_sync(client, factory, h)
    assert len(trophy_calls(fake)) == 4
    assert rows(factory, pid, "psn")["1"].earned


def clear_psn_backoff(factory, pid):
    with factory() as db:
        for item in db.scalars(select(PSNLibraryItem).where(PSNLibraryItem.profile_id == pid)):
            failed = (item.raw_data or {}).get("trophy_failures") or {}
            item.raw_data = {
                **item.raw_data,
                "trophy_failures": {k: {**v, "retry_at": "2000-01-01T00:00:00+00:00"} for k, v in failed.items()},
            }
        db.commit()


def test_a_failing_trophy_list_does_not_fail_the_sync_and_is_retried(client, factory, fake, monkeypatch):
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_list_status = 404
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["achievements_failed"] == 1 and summary["achievements_checked"] == 0
    assert rows(factory, pid, "psn") == {}
    fake.trophy_list_status = 200
    _, summary, _ = run_sync(client, factory, h)
    assert summary["achievements_checked"] == 0  # backing off
    clear_psn_backoff(factory, pid)
    _, summary, _ = run_sync(client, factory, h)
    assert summary["achievements_checked"] == 1 and len(rows(factory, pid, "psn")) == 3


def test_trophy_detail_requests_per_sync_are_bounded(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    monkeypatch.setattr(psn, "ACHIEVEMENT_LIST_LIMIT", 1)
    fake.titles = []
    fake.links = {}
    fake.trophies = [
        trophy("NPWR1_00", "One", platform="PS5", progress=1, last="2024-01-01T00:00:00Z"),
        trophy("NPWR2_00", "Two", platform="PS5", progress=1, last="2024-06-01T00:00:00Z"),
    ]
    fake.trophy_lists["NPWR2_00"] = (trophy_defs(), trophy_state())
    run_sync(client, factory, h)
    assert [c[1].split("/npCommunicationIds/")[1].split("/")[0] for c in trophy_calls(fake)] == ["NPWR2_00"] * 2
    run_sync(client, factory, h)
    assert {c[1].split("/npCommunicationIds/")[1].split("/")[0] for c in trophy_calls(fake)} == {"NPWR1_00", "NPWR2_00"}


# ---------------------------------------------------------------------------------------------------
# API


def seed_library(factory, pid, igdb_id=500, *, steam_app="10"):
    """A matched Steam item with achievements, for read-only API tests."""
    with factory() as db:
        if not db.get(IGDBGame, igdb_id):
            db.add(IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", cover_url="//c/t_thumb/x.jpg", raw_data={}))
        db.add(SteamLibraryItem(profile_id=pid, app_id=steam_app, source_title="Hades", igdb_id=igdb_id, raw_data={}))
        db.commit()


def t(day):
    from datetime import datetime, timezone

    return datetime(2026, 3, day, 12, tzinfo=timezone.utc)


def put(factory, pid, items, *, store="steam", key="10", game_key=None):
    from app.achievements import replace_achievements

    with factory() as db:
        replace_achievements(db, pid, store, key, game_key or key, items)
        db.commit()


def ach(i, name, *, earned=False, at=None, rarity=None, hidden=False, **extra):
    return {"achievement_id": i, "name": name, "description": f"{name} text", "hidden": hidden, "earned": earned,
            "earned_at": at, "rarity": rarity, **extra}  # fmt: skip


def test_game_achievements_are_sorted_summarised_and_hidden_ones_masked(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    put(
        factory,
        pid,
        [
            ach("a", "Old", earned=True, at=t(1), rarity=50),
            ach("b", "New", earned=True, at=t(5), rarity=10),
            ach("c", "Common locked", rarity=70),
            ach("d", "Rare locked", rarity=2),
            ach("e", "Secret", rarity=30, hidden=True),
            ach("f", "Secret earned", earned=True, at=t(3), hidden=True),
        ],
    )
    body = client.get("/api/v1/games/500/achievements", headers=h).json()
    [store] = body["stores"]
    assert (store["store"], store["item_key"], store["title"]) == ("steam", "10", "Hades")
    assert store["summary"] == {"total": 6, "earned": 3, "locked": 3, "percent": 50}
    assert [a["id"] for a in store["achievements"]] == ["b", "f", "a", "c", "e", "d"]
    secret = store["achievements"][4]
    assert secret["name"] == "Hidden achievement" and secret["description"] is None and secret["hidden"] is True
    assert store["achievements"][1]["name"] == "Secret earned"  # earned ones show their name
    revealed = client.get("/api/v1/games/500/achievements?reveal=1", headers=h).json()["stores"][0]["achievements"]
    assert next(a for a in revealed if a["id"] == "e")["name"] == "Secret"


def test_trophy_summary_counts_by_type(client, factory):
    pid, h = new_profile(client)
    with factory() as db:
        db.add(IGDBGame(igdb_id=700, name="Game One", raw_data={}))
        db.add(PSNLibraryItem(profile_id=pid, title_id="concept:1", source_title="Game One", igdb_id=700, raw_data={}))
        db.commit()
    put(
        factory,
        pid,
        [
            ach("0", "Plat", earned=True, at=t(2), trophy_type="platinum", group_id="default"),
            ach("1", "Gold", trophy_type="gold", group_id="default"),
            ach("2", "Bronze", earned=True, at=t(1), trophy_type="bronze", group_id="001"),
        ],
        store="psn",
        key="concept:1",
        game_key="NPWR1_00",
    )
    [store] = client.get("/api/v1/games/700/achievements", headers=h).json()["stores"]
    assert store["game_key"] == "NPWR1_00" and store["summary"]["by_type"]["gold"] == {"earned": 0, "total": 1}
    assert store["summary"]["by_type"]["platinum"] == {"earned": 1, "total": 1}
    assert store["achievements"][0]["trophy_type"] == "platinum" and store["achievements"][2]["group"] == "default"


def test_a_game_without_achievements_is_empty_and_an_unknown_game_is_404(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    assert client.get("/api/v1/games/500/achievements", headers=h).json() == {"igdb_id": 500, "stores": []}
    assert client.get("/api/v1/games/12345/achievements", headers=h).status_code == 404
    assert client.get("/api/v1/games/500/achievements").status_code == 401


def test_recent_unlocks_are_newest_first_limited_and_profile_scoped(client, factory):
    me, h = new_profile(client, "Me")
    other, oh = new_profile(client, "Other")
    seed_library(factory, me)
    seed_library(factory, other, 501, steam_app="77")
    put(
        factory,
        me,
        [
            ach("a", "Early", earned=True, at=t(1), rarity=5, icon_url="https://x/a.jpg"),
            ach("b", "Late", earned=True, at=t(9), rarity=1),
            ach("c", "Locked"),
        ],
    )
    put(factory, other, [ach("z", "Not yours", earned=True, at=t(20))], key="77")
    # Not in the library (no matched game): never listed.
    put(factory, me, [ach("q", "Orphan", earned=True, at=t(25))], key="999")
    body = client.get("/api/v1/achievements/recent", headers=h).json()
    assert [u["name"] for u in body["unlocks"]] == ["Late", "Early"]
    first = body["unlocks"][0]
    assert first["igdb_id"] == 500 and first["game_name"] == "Game 500" and first["store"] == "steam"
    assert first["cover_url"] and first["rarity"] == 1 and first["earned_at"].startswith("2026-03-09")
    assert [u["name"] for u in client.get("/api/v1/achievements/recent?limit=1", headers=h).json()["unlocks"]] == [
        "Late"
    ]
    assert [u["name"] for u in client.get("/api/v1/achievements/recent", headers=oh).json()["unlocks"]] == ["Not yours"]
    assert client.get("/api/v1/achievements/recent?limit=0", headers=h).status_code == 422
    assert client.get("/api/v1/achievements/recent").status_code == 401


def test_stats_include_totals_months_and_rarest_unlocks(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    now = utcnow()
    put(
        factory,
        pid,
        [
            ach("a", "Now", earned=True, at=now, rarity=9),
            ach("b", "Now too", earned=True, at=now, rarity=0.5),
            ach("c", "Old", earned=True, at=now - timedelta(days=500), rarity=0.1),
            ach("d", "Locked", rarity=0.01),
            ach("e", "No rarity", earned=True, at=now),
        ],
    )
    stats = client.get("/api/v1/stats", headers=h).json()["achievements"]
    assert (stats["total"], stats["unlocked"]) == (5, 4)
    assert len(stats["by_month"]) == 12 and stats["by_month"][-1] == {"month": now.strftime("%Y-%m"), "count": 3}
    assert sum(m["count"] for m in stats["by_month"]) == 3  # the old unlock is outside the 12 months
    assert [r["name"] for r in stats["rarest"]] == ["Old", "Now too", "Now"]
    empty = client.get("/api/v1/stats", headers=new_profile(client, "Empty")[1]).json()["achievements"]
    assert empty["unlocked"] == 0 and empty["rarest"] == [] and len(empty["by_month"]) == 12


def test_export_includes_achievements_and_never_secrets(client, factory):
    pid, h = new_profile(client)
    other, oh = new_profile(client, "Other")
    seed_library(factory, pid)
    with factory() as db:
        column = BoardColumn(profile_id=pid, name="Owned", position=1)
        db.add(column)
        db.flush()
        db.add(BoardCard(profile_id=pid, igdb_id=500, column_id=column.id, position=1))
        db.commit()
    put(factory, pid, [ach("s", "Secret", earned=False, hidden=True, rarity=3)])
    put(factory, pid, [ach("a", "Mine", earned=True, at=t(2))], key="10", game_key="10")  # same list: replaced
    doc = client.get("/api/v1/export.json", headers=h).json()
    [entry] = doc["games"][0]["steam"]
    assert [a["name"] for a in entry["achievements"]] == ["Mine"] and entry["achievements"][0]["earned"] is True
    assert set(entry["achievements"][0]) >= {"id", "name", "description", "icon_url", "earned_at", "rarity", "hidden"}
    assert client.get("/api/v1/export.json", headers=oh).json()["games"] == []


def test_deleting_a_profile_removes_its_achievements(client, factory):
    pid, h = new_profile(client)
    other, _ = new_profile(client, "Other")
    seed_library(factory, pid)
    put(factory, pid, [ach("a", "Mine", earned=True, at=t(2))])
    put(factory, other, [ach("a", "Theirs", earned=True, at=t(2))], key="55")
    assert client.delete(f"/api/v1/profiles/{pid}").status_code == 204
    with factory() as db:
        assert [a.name for a in db.scalars(select(Achievement))] == ["Theirs"]
        assert db.get(Profile, pid) is None
        assert db.scalar(select(BoardCard)) is None


def test_csp_allows_steam_and_playstation_icons(client):
    csp = client.get("/api/v1/health").headers["content-security-policy"]
    assert "https://*.steamstatic.com" in csp and "https://*.playstation.net" in csp


# ---------------------------------------------------------------------------------------------------
# review fixes: backfill, backoff, refresh, concurrency, hidden icons, moving trophy lists


def test_hidden_locked_achievements_do_not_leak_their_icons(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    put(
        factory,
        pid,
        [
            ach("e", "Secret", hidden=True, icon_url="https://x/e.jpg", icon_locked_url="https://x/e_gray.jpg"),
            ach("f", "Done", hidden=True, earned=True, at=t(2), icon_url="https://x/f.jpg", icon_locked_url="https://x/f_gray.jpg"),
        ],
    )  # fmt: skip
    got = {
        a["id"]: a for a in client.get("/api/v1/games/500/achievements", headers=h).json()["stores"][0]["achievements"]
    }
    assert (
        got["e"]["name"] == "Hidden achievement"
        and got["e"]["icon_url"] is None
        and got["e"]["icon_locked_url"] is None
    )
    assert got["f"]["icon_url"] == "https://x/f.jpg"
    shown = client.get("/api/v1/games/500/achievements?reveal=1", headers=h).json()["stores"][0]["achievements"]
    assert {a["id"]: a for a in shown}["e"]["icon_url"] == "https://x/e.jpg"


def test_unlocks_carry_their_list_key(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    put(factory, pid, [ach("a", "One", earned=True, at=t(1), rarity=5)])
    [unlock] = client.get("/api/v1/achievements/recent", headers=h).json()["unlocks"]
    assert unlock["game_key"] == "10" and unlock["store"] == "steam"
    assert client.get("/api/v1/stats", headers=h).json()["achievements"]["rarest"][0]["game_key"] == "10"


def test_upgraded_installs_are_queued_for_a_backfill(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0010_achievements")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO steam_library_items (profile_id,app_id,source_title,playtime_forever,achievements_playtime,"
            "app_type,first_seen_at,last_seen_at,updated_at,achievements_earned,achievements_total,raw_data) VALUES (1,'10','Hades',60,60,'game','2026-01-01','2026-01-01','2026-01-01',2,4,'{}')"
        )
    alembic("upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT achievements_playtime, achievements_earned FROM steam_library_items").fetchone() == (
            None,
            2,
        )
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def cols(engine):
        return {
            c["name"]: (str(c["type"]), c["nullable"]) for c in inspect(engine).get_columns("steam_schema_failures")
        }

    assert cols(migrated) == cols(fresh)
    alembic("downgrade", "0010_achievements")


def test_failing_schemas_back_off_instead_of_blocking_every_sync(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    apps = [str(i) for i in range(10, 16)]
    for a in apps:
        define(steam_fake, a)
    steam_fake.schema_fails.update(apps[:3])
    lib = [{"appid": a, "name": a, "playtime_forever": 60, "rtime_last_played": 2000 - int(a)} for a in apps]
    steam_sync(factory, pid, lib, monkeypatch)
    # Three failures close the budget: the games behind them are not asked about for nothing.
    assert steam_fake.count("player") == 3 and steam_fake.count("schema") == 3 and rows(factory, pid) == {}
    steam_sync(factory, pid, lib, monkeypatch)
    assert {k for k, _ in lists(factory, pid)} == set(apps[3:])  # progress behind the failing ones
    assert steam_fake.count("schema") == 6
    before = len(steam_fake.calls)
    steam_sync(factory, pid, lib, monkeypatch)
    assert len(steam_fake.calls) == before  # the failing ones wait for their delay
    with factory() as db:
        assert {f.app_id: f.failures for f in db.scalars(select(SteamSchemaFailure))} == dict.fromkeys(apps[:3], 1)


def test_the_delay_after_a_schema_failure_doubles_up_to_thirty_days(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_fake.schema_fails.add("10")
    delays = []
    for _ in range(4):
        steam_sync(factory, pid, owned(), monkeypatch)
        with factory() as db:
            failure = db.get(SteamSchemaFailure, "10")
            delays.append(round((aware(failure.retry_at) - utcnow()).total_seconds() / 3600))
        clear_backoff(factory)
    assert delays == [6, 12, 24, 48]
    with factory() as db:
        db.get(SteamSchemaFailure, "10").failures = 40
        db.commit()
    steam_sync(factory, pid, owned(), monkeypatch)
    with factory() as db:
        assert aware(db.get(SteamSchemaFailure, "10").retry_at) - utcnow() <= steam.SCHEMA_RETRY_MAX


def test_a_successful_fetch_forgets_the_failures(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_fake.schema_fails.add("10")
    steam_sync(factory, pid, owned(), monkeypatch)
    steam_fake.schema_fails.clear()
    clear_backoff(factory)
    steam_sync(factory, pid, owned(), monkeypatch)
    with factory() as db:
        assert db.scalar(select(SteamSchemaFailure)) is None and len(rows(factory, pid)) == 4


def test_an_empty_schema_for_a_game_with_achievements_is_a_failure_not_cached(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    steam_fake.schema["10"] = []
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert summary["achievement_details_failed"] == 1 and rows(factory, pid) == {}
    with factory() as db:
        assert db.get(SteamAppSchema, "10") is None and db.get(SteamSchemaFailure, "10") is not None
    define(steam_fake)
    clear_backoff(factory)
    steam_sync(factory, pid, owned(), monkeypatch)
    assert len(rows(factory, pid)) == 4


def test_a_previously_cached_empty_schema_is_fetched_again(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    with factory() as db:
        db.add(SteamAppSchema(app_id="10", achievements=[], fetched_at=utcnow()))
        db.commit()
    steam_sync(factory, pid, owned(), monkeypatch)
    assert len(rows(factory, pid)) == 4 and steam_fake.count("schema") == 1


def test_a_concurrent_insert_of_the_same_schema_does_not_fail_the_sync(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    define(steam_fake)
    real = steam.fetch_schema

    def racing(creds, app_id):
        definitions = real(creds, app_id)
        with factory() as other:  # another profile's sync stored it while this one was fetching
            other.add(SteamAppSchema(app_id=app_id, achievements=[], fetched_at=utcnow() - timedelta(days=40)))
            other.commit()
        return definitions

    monkeypatch.setattr(steam, "fetch_schema", racing)
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert summary["skipped_sources"] == [] and len(rows(factory, pid)) == 4
    with factory() as db:
        assert len(db.get(SteamAppSchema, "10").achievements) == 4  # the winner's row was updated


def test_old_schemas_are_refreshed_without_a_playtime_change(client, factory, steam_fake, monkeypatch):
    one, _ = new_profile(client, "One")
    two, _ = new_profile(client, "Two")
    define(steam_fake)
    steam_sync(factory, one, owned(), monkeypatch)
    steam_sync(factory, two, owned(), monkeypatch)
    with factory() as db:
        db.get(SteamAppSchema, "10").fetched_at = utcnow() - timedelta(days=90)
        db.commit()
    steam_fake.percents["10"][0]["percent"] = 10
    steam_fake.schema["10"][0]["displayName"] = "Renamed"
    steam_sync(factory, one, owned(), monkeypatch)
    assert steam_fake.count("schema") == 2 and steam_fake.count("player") == 2  # no player call: playtime unchanged
    for pid in (one, two):  # the shared definitions update every profile's rows
        assert rows(factory, pid)["A"].rarity == 10.0 and rows(factory, pid)["A"].name == "Renamed"
    steam_sync(factory, one, owned(), monkeypatch)
    assert steam_fake.count("schema") == 2  # fresh again


def test_the_refresh_pass_is_bounded_oldest_first_and_backs_off(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    monkeypatch.setattr(steam, "SCHEMA_REFRESH_LIMIT", 2)
    apps = ["10", "20", "30"]
    for a in apps:
        define(steam_fake, a)
    lib = [{"appid": a, "name": a, "playtime_forever": 60} for a in apps]
    steam_sync(factory, pid, lib, monkeypatch)
    with factory() as db:
        for age, a in zip((40, 80, 60), apps):
            db.get(SteamAppSchema, a).fetched_at = utcnow() - timedelta(days=age)
        db.commit()
    steam_fake.calls.clear()
    steam_fake.schema_fails.add("20")
    steam_sync(factory, pid, lib, monkeypatch)
    assert [c[1] for c in steam_fake.calls if c[0] == "schema"] == ["20", "30"]  # the oldest two; 20 failed
    with factory() as db:
        assert db.get(SteamSchemaFailure, "20") is not None
    steam_fake.calls.clear()
    steam_sync(factory, pid, lib, monkeypatch)
    assert [c[1] for c in steam_fake.calls if c[0] == "schema"] == ["10"]  # 20 backs off, 30 is fresh
    assert len(lists(factory, pid)) == 3  # the old data stays while refreshes fail


def test_failing_trophy_lists_back_off_and_do_not_block_the_others(client, factory, fake, monkeypatch):
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.titles, fake.links = [], {}
    fake.trophies = [
        trophy(f"NPWR{i}_00", f"Game {i}", platform="PS5", progress=1, last=f"2024-0{i}-01T00:00:00Z")
        for i in range(1, 6)
    ]
    for i in range(1, 6):
        fake.trophy_lists[f"NPWR{i}_00"] = (trophy_defs(), trophy_state())
    fake.trophy_list_fails = {"NPWR5_00", "NPWR4_00", "NPWR3_00"}  # the most recent three  # fmt: skip
    _, summary, _ = run_sync(client, factory, h)
    assert summary["achievements_failed"] == 3 and summary["achievements_checked"] == 0
    _, summary, _ = run_sync(client, factory, h)  # the failing three are left alone: the others get through
    assert summary["achievements_failed"] == 0 and summary["achievements_checked"] == 2
    assert {k for k, _ in lists(factory, pid, "psn")} == {"trophy:NPWR1_00", "trophy:NPWR2_00"}
    with factory() as db:
        marks = db.get(PSNLibraryItem, (pid, "trophy:NPWR5_00")).raw_data["trophy_failures"]["NPWR5_00"]
        assert marks["count"] == 1
        for key in ("trophy:NPWR3_00", "trophy:NPWR4_00", "trophy:NPWR5_00"):
            item = db.get(PSNLibraryItem, (pid, key))
            item.raw_data = {
                **item.raw_data,
                "trophy_failures": {
                    k: {**v, "retry_at": "2000-01-01T00:00:00+00:00"}
                    for k, v in item.raw_data["trophy_failures"].items()
                },
            }
        db.commit()
    fake.trophy_list_fails = set()
    _, summary, _ = run_sync(client, factory, h)
    assert summary["achievements_checked"] == 3
    with factory() as db:
        assert db.get(PSNLibraryItem, (pid, "trophy:NPWR5_00")).raw_data["trophy_failures"] == {}


def test_a_trophy_list_that_moves_between_items_takes_its_rows_and_marker_along(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.titles.append(
        {"titleId": "PPSA2", "name": "Game Two", "category": "ps5_native_game", "playDuration": "PT1H", "concept": {"id": 2},
         "playCount": 1, "firstPlayedDateTime": "2024-01-01T10:00:00Z", "lastPlayedDateTime": "2024-02-01T10:00:00Z"}
    )  # fmt: skip
    run_sync(client, factory, h)
    assert lists(factory, pid, "psn") == {("concept:1", "NPWR1_00")}
    # As if the list had been stored under the other game before it was linked to this one.
    with factory() as db:
        one, two = db.get(PSNLibraryItem, (pid, "concept:1")), db.get(PSNLibraryItem, (pid, "concept:2"))
        markers = one.raw_data["trophy_markers"]
        two.raw_data = {
            **two.raw_data,
            "trophy_markers": markers,
            "trophy_failures": {"NPWR1_00": {"count": 1, "retry_at": "2000-01-01T00:00:00+00:00"}},
        }
        one.raw_data = {**one.raw_data, "trophy_markers": {}}
        for row in db.scalars(select(Achievement).where(Achievement.store == "psn")):
            row.item_key = "concept:2"
        db.commit()
    run_sync(client, factory, h)
    assert lists(factory, pid, "psn") == {("concept:1", "NPWR1_00")}
    with factory() as db:
        two = db.get(PSNLibraryItem, (pid, "concept:2"))
        assert "NPWR1_00" not in (two.raw_data.get("trophy_markers") or {})
        assert "NPWR1_00" not in (two.raw_data.get("trophy_failures") or {})
        assert "NPWR1_00" in db.get(PSNLibraryItem, (pid, "concept:1")).raw_data["trophy_markers"]


def test_rows_of_a_list_the_item_no_longer_has_are_dropped(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    put(factory, pid, [ach("9", "Old list trophy")], store="psn", key="concept:1", game_key="NPWR0_00")
    run_sync(client, factory, h)
    with factory() as db:
        keys = {(r.item_key, r.game_key) for r in db.scalars(select(Achievement).where(Achievement.store == "psn"))}
    assert keys == {("concept:1", "NPWR1_00")}


# ---------------------------------------------------------------------------------------------------
# migration


def test_migration_0010_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0009_sync_heartbeat")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='achievements'").fetchone()
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine, table):
        insp = inspect(engine)
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns(table)},
            sorted(i["name"] for i in insp.get_indexes(table)),
            insp.get_pk_constraint(table)["constrained_columns"],
            sorted(u["name"] for u in insp.get_unique_constraints(table)),
        )

    for table in ("achievements", "steam_app_schemas", "steam_schema_failures"):
        assert shape(migrated, table) == shape(fresh, table)
    with sqlite3.connect(db_file) as con:
        con.execute(
            "INSERT INTO achievements (profile_id,store,item_key,game_key,achievement_id,name) "
            "VALUES (1,'steam','1','1','A','x')"
        )
        assert con.execute("SELECT hidden, earned FROM achievements").fetchone() == (0, 0)
    alembic("downgrade", "0009_sync_heartbeat")
