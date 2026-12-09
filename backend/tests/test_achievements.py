"""Per-achievement data: Steam and PlayStation syncs, schema caching, the API, stats and export."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import delete, select

from app import igdb as igdb_module
from app import psn, steam
from app.achievements import aware
from app.models import (
    Achievement,
    BoardCard,
    BoardColumn,
    IGDBGame,
    PSNLibraryItem,
    SteamAppSchema,
    SteamLibraryItem,
    SteamWishlistItem,
    TrophyGroup,
    utcnow,
)
from tests.fakes import psn_connect, psn_fake_igdb, psn_run_sync, steam_sync, trophy
from tests.helpers import ach, new_profile, other_profile, put, seed_library, t
from tests.resume import assert_resumed_sync_equals_one_run


@pytest.fixture
def fake(fake_psn):
    return fake_psn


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


def age_failed_schemas(factory, days=2):
    """Make the failed (empty) definitions older than the one-day retry."""
    with factory() as db:
        for schema in db.scalars(select(SteamAppSchema)):
            if schema.achievements == []:
                schema.fetched_at = utcnow() - timedelta(days=days)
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
    one, _ = new_profile(client)
    two = other_profile(factory)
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


@pytest.mark.parametrize("failure", ["http_500", "empty_schema"])
def test_failed_definitions_keep_the_progress_and_retry_next_sync(client, factory, steam_fake, monkeypatch, failure):
    pid, _ = new_profile(client)
    define(steam_fake)
    if failure == "http_500":
        steam_fake.schema_fails.add("10")
    else:  # a game that has achievements but whose schema comes back empty
        steam_fake.schema["10"] = []
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert summary["achievement_details_failed"] == 1
    assert [s["source"] for s in summary["skipped_sources"]] == ["achievement details"]
    with factory() as db:
        item = db.get(SteamLibraryItem, (pid, "10"))
        assert (item.achievements_earned, item.achievements_total) == (2, 4)  # aggregate still stored
        assert item.achievements_playtime is None  # so the next sync looks again
    assert rows(factory, pid) == {}
    steam_fake.schema_fails.clear()
    define(steam_fake)
    summary = steam_sync(factory, pid, owned(), monkeypatch)
    assert steam_fake.count("schema") == 1  # the failed app is not asked again right away
    age_failed_schemas(factory)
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
    return [c for c in fake.calls if "/npCommunicationIds/" in c[1] and not c[1].endswith("/trophyGroups")]


def group_calls(fake):
    return [c for c in fake.calls if c[1].endswith("/trophyGroups")]


def psn_setup(client, factory, fake, monkeypatch, progress=40):
    pid, h = new_profile(client)
    psn_connect(client, h)
    psn_fake_igdb(monkeypatch, {"Game One": 700})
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
    status, summary, error = psn_run_sync(client, factory, h)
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
    psn_run_sync(client, factory, h)
    assert {c[2]["params"]["npServiceName"] for c in trophy_calls(fake)} == {"trophy"}


def test_unchanged_trophy_lists_are_not_fetched_again(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    psn_run_sync(client, factory, h)
    assert len(trophy_calls(fake)) == 2
    psn_run_sync(client, factory, h)
    assert len(trophy_calls(fake)) == 2
    # An earned trophy changes progress and the marker.
    fake.trophies = [trophy("NPWR1_00", "Game One", platform="PS5", progress=70, last="2024-07-01T00:00:00Z")]
    fake.trophy_lists = {"NPWR1_00": (trophy_defs(), trophy_state(0, 1, 2))}
    psn_run_sync(client, factory, h)
    assert len(trophy_calls(fake)) == 4
    assert rows(factory, pid, "psn")["1"].earned


PACK = {
    "trophyGroupId": "001",
    "trophyGroupName": "Extra Pack",
    "trophyGroupIconUrl": "http://psnobj.prod.dl.playstation.net/p.png",
}
BASE = {"trophyGroupId": "default", "trophyGroupName": "Main Game"}


def stored_groups(factory):
    with factory() as db:
        return {(g.group_id): (g.name, g.icon_url) for g in db.scalars(select(TrophyGroup))}


def test_trophy_group_names_are_fetched_and_stored_with_the_list(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_groups = {"NPWR1_00": [BASE, PACK]}
    psn_run_sync(client, factory, h)
    assert stored_groups(factory) == {
        "default": ("Main Game", None),
        "001": ("Extra Pack", "https://psnobj.prod.dl.playstation.net/p.png"),
    }
    [call] = group_calls(fake)
    assert call[2]["params"]["npServiceName"] == "trophy2"
    [store] = client.get("/api/v1/games/700/achievements", headers=h).json()["stores"]
    assert store["groups"] == [
        {"id": "default", "name": "Main Game", "icon_url": None, "earned": 1, "total": 2, "complete": False},
        {"id": "001", "name": "Extra Pack", "icon_url": "https://psnobj.prod.dl.playstation.net/p.png", "earned": 1, "total": 1, "complete": True},
    ]  # fmt: skip


def test_trophy_group_names_are_only_fetched_when_a_list_is_read_again(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_groups = {"NPWR1_00": [BASE, PACK]}
    psn_run_sync(client, factory, h)
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 1
    fake.trophy_groups = {"NPWR1_00": [BASE, {**PACK, "trophyGroupName": "Renamed"}]}
    fake.trophies = [trophy("NPWR1_00", "Game One", platform="PS5", progress=70, last="2024-07-01T00:00:00Z")]
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 2 and stored_groups(factory)["001"][0] == "Renamed"


def test_a_failing_groups_request_does_not_fail_the_sync_and_groups_get_generic_names(
    client, factory, fake, monkeypatch
):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_groups_status = 404
    status, summary, error = psn_run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["achievements_checked"] == 1 and not summary.get("achievements_failed")
    assert stored_groups(factory) == {} and set(rows(factory, pid, "psn")) == {"0", "1", "2"}
    [store] = client.get("/api/v1/games/700/achievements", headers=h).json()["stores"]
    assert [(g["id"], g["name"], g["earned"], g["total"], g["complete"]) for g in store["groups"]] == [
        ("default", "Base game", 1, 2, False),
        ("001", "DLC 1", 1, 1, True),
    ]


def test_a_failed_refetch_keeps_the_names_already_stored(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_groups = {"NPWR1_00": [BASE, PACK]}
    psn_run_sync(client, factory, h)
    fake.trophy_groups_status = 500
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    fake.trophies = [trophy("NPWR1_00", "Game One", platform="PS5", progress=70, last="2024-07-01T00:00:00Z")]
    psn_run_sync(client, factory, h)
    assert stored_groups(factory)["001"][0] == "Extra Pack"


def legacy_lists(factory, fake):
    """Lists synced before group names were stored: trophies and markers are there, the group rows are not."""
    with factory() as db:
        db.execute(delete(TrophyGroup))
        db.commit()
    fake.calls.clear()


def many_lists(client, factory, fake, monkeypatch, n):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.titles, fake.links = [], {}
    fake.trophies = [trophy(f"NPWR{i}_00", f"Game {i}", platform="PS5", progress=1) for i in range(1, n + 1)]
    for i in range(1, n + 1):
        fake.trophy_lists[f"NPWR{i}_00"] = (trophy_defs(), trophy_state())
        fake.trophy_groups[f"NPWR{i}_00"] = [BASE, PACK]
    return pid, h


def test_unchanged_lists_without_groups_get_them_backfilled_without_rereading_trophies(
    client, factory, fake, monkeypatch
):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_groups = {"NPWR1_00": [BASE, PACK]}
    psn_run_sync(client, factory, h)
    legacy_lists(factory, fake)
    assert stored_groups(factory) == {}
    _, summary, _ = psn_run_sync(client, factory, h)
    assert trophy_calls(fake) == [] and len(group_calls(fake)) == 1
    assert set(stored_groups(factory)) == {"default", "001"}
    assert not summary.get("skipped")
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 1  # has groups now


def test_lists_that_already_have_groups_are_not_fetched_again(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.trophy_groups = {"NPWR1_00": [BASE, PACK]}
    psn_run_sync(client, factory, h)
    fake.calls.clear()
    psn_run_sync(client, factory, h)
    assert group_calls(fake) == [] and trophy_calls(fake) == []


def test_group_backfill_is_capped_per_sync(client, factory, fake, monkeypatch):
    monkeypatch.setattr(psn, "GROUP_BACKFILL_LIMIT", 2)
    pid, h = many_lists(client, factory, fake, monkeypatch, 5)
    fake.trophy_groups_status = 404  # the sync itself stores no names
    psn_run_sync(client, factory, h)
    fake.trophy_groups_status = 200
    with factory() as db:  # forget the failure marks: these lists are legacy
        for item in db.scalars(select(PSNLibraryItem)):
            item.raw_data = {k: v for k, v in item.raw_data.items() if k != "trophy_group_checks"}
        db.commit()
    fake.calls.clear()
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 2 and trophy_calls(fake) == []
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 4
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 5


def test_failed_or_empty_group_lookups_do_not_break_the_sync_or_repeat_every_sync(client, factory, fake, monkeypatch):
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    pid, h = many_lists(client, factory, fake, monkeypatch, 2)
    fake.trophy_groups["NPWR2_00"] = []  # answers, but with nothing
    fake.trophy_groups_status = 404
    status, summary, error = psn_run_sync(client, factory, h)
    assert status == "completed", error
    fake.trophy_groups_status = 200
    fake.calls.clear()
    psn_run_sync(client, factory, h)
    assert group_calls(fake) == []  # backed off for a day
    with factory() as db:
        for item in db.scalars(select(PSNLibraryItem)):
            checks = item.raw_data.get("trophy_group_checks") or {}
            item.raw_data = {
                **item.raw_data,
                "trophy_group_checks": {k: {**v, "retry_at": "2000-01-01T00:00:00+00:00"} for k, v in checks.items()},
            }
        db.commit()
    psn_run_sync(client, factory, h)
    assert len(group_calls(fake)) == 2
    assert {g for g in stored_groups(factory)} == {"default", "001"}  # NPWR1 got its names
    fake.calls.clear()
    psn_run_sync(client, factory, h)
    assert group_calls(fake) == []  # NPWR2 answered empty: marked done


def test_an_auth_error_stops_the_group_backfill(client, factory, fake, monkeypatch):
    pid, h = many_lists(client, factory, fake, monkeypatch, 3)
    fake.trophy_groups_status = 404
    psn_run_sync(client, factory, h)
    fake.trophy_groups_status = 401
    with factory() as db:
        for item in db.scalars(select(PSNLibraryItem)):
            item.raw_data = {k: v for k, v in item.raw_data.items() if k != "trophy_group_checks"}
        db.commit()
    fake.calls.clear()
    status, summary, _ = psn_run_sync(client, factory, h)
    assert status == "completed" and len(group_calls(fake)) == 1
    assert stored_groups(factory) == {}


def test_steam_lists_have_no_groups(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    put(factory, pid, [ach("a", "One")])
    [store] = client.get("/api/v1/games/500/achievements", headers=h).json()["stores"]
    assert store["groups"] == []


def clear_psn_backoff(factory, pid):
    with factory() as db:
        for item in db.scalars(select(PSNLibraryItem).where(PSNLibraryItem.profile_id == pid)):
            failed = (item.raw_data or {}).get("trophy_failures") or {}
            item.raw_data = {
                **item.raw_data,
                "trophy_failures": {k: {**v, "retry_at": "2000-01-01T00:00:00+00:00"} for k, v in failed.items()},
            }
        db.commit()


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
    psn_run_sync(client, factory, h)
    assert [c[1].split("/npCommunicationIds/")[1].split("/")[0] for c in trophy_calls(fake)] == ["NPWR2_00"] * 2
    psn_run_sync(client, factory, h)
    assert {c[1].split("/npCommunicationIds/")[1].split("/")[0] for c in trophy_calls(fake)} == {"NPWR1_00", "NPWR2_00"}


# ---------------------------------------------------------------------------------------------------
# API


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
    assert client.get("/api/v1/games/500/achievements", headers=h).json() == {
        "igdb_id": 500,
        "no_achievements": False,
        "stores": [],
    }
    assert client.get("/api/v1/games/12345/achievements", headers=h).status_code == 404


def test_recent_unlocks_are_newest_first_limited_and_profile_scoped(client, factory):
    me, h = new_profile(client)
    other = other_profile(factory)
    seed_library(factory, me)
    seed_library(factory, other, 501, steam_app="77")
    put(
        factory,
        me,
        [
            ach("a", "Early", earned=True, at=t(1), rarity=5, icon_url="https://cdn.steamstatic.com/a.jpg"),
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
    assert (
        first["game_key"] == "10"
        and first["igdb_id"] == 500
        and first["game_name"] == "Game 500"
        and first["store"] == "steam"
    )
    assert first["cover_url"] and first["rarity"] == 1 and first["earned_at"].startswith("2026-03-09")
    assert [u["name"] for u in client.get("/api/v1/achievements/recent?limit=1", headers=h).json()["unlocks"]] == [
        "Late"
    ]
    assert client.get("/api/v1/achievements/recent?limit=0", headers=h).status_code == 422


def test_stats_include_totals_months_and_rarest_unlocks(client, factory):
    pid, h = new_profile(client)
    empty = client.get("/api/v1/stats").json()["achievements"]
    assert empty["unlocked"] == 0 and empty["rarest"] == [] and len(empty["by_month"]) == 12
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
    assert client.get("/api/v1/stats", headers=h).json()["achievements"]["rarest"][0]["game_key"] == "10"


def test_export_includes_achievements(client, factory):
    pid, h = new_profile(client)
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


# ---------------------------------------------------------------------------------------------------
# review fixes: backfill, backoff, refresh, concurrency, hidden icons, moving trophy lists


def test_hidden_locked_achievements_do_not_leak_their_icons(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    put(
        factory,
        pid,
        [
            ach("e", "Secret", hidden=True, icon_url="https://cdn.steamstatic.com/e.jpg", icon_locked_url="https://cdn.steamstatic.com/e_gray.jpg"),
            ach("f", "Done", hidden=True, earned=True, at=t(2), icon_url="https://cdn.steamstatic.com/f.jpg", icon_locked_url="https://cdn.steamstatic.com/f_gray.jpg"),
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
    assert got["f"]["icon_url"] == "https://cdn.steamstatic.com/f.jpg"
    shown = client.get("/api/v1/games/500/achievements?reveal=1", headers=h).json()["stores"][0]["achievements"]
    assert {a["id"]: a for a in shown}["e"]["icon_url"] == "https://cdn.steamstatic.com/e.jpg"


def test_failing_schemas_are_retried_after_a_day_and_do_not_block_the_others(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    apps = [str(i) for i in range(10, 16)]
    for a in apps:
        define(steam_fake, a)
    steam_fake.schema_fails.update(apps[:3])
    lib = [{"appid": a, "name": a, "playtime_forever": 60, "rtime_last_played": 2000 - int(a)} for a in apps]
    steam_sync(factory, pid, lib, monkeypatch)
    # Every failure is stored as an empty row; the games behind them still get their details.
    assert {k for k, _ in lists(factory, pid)} == set(apps[3:]) and steam_fake.count("schema") == 6
    with factory() as db:
        empty = {s.app_id: aware(s.fetched_at) for s in db.scalars(select(SteamAppSchema)) if not s.achievements}
        assert set(empty) == set(apps[:3]) and all(utcnow() - at < timedelta(minutes=1) for at in empty.values())
    before = len(steam_fake.calls)
    steam_sync(factory, pid, lib, monkeypatch)
    assert len(steam_fake.calls) == before  # the failing ones wait for their day
    age_failed_schemas(factory)
    steam_fake.schema_fails.clear()
    steam_sync(factory, pid, lib, monkeypatch)
    assert {k for k, _ in lists(factory, pid)} == set(apps) and steam_fake.count("schema") == 9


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


def test_a_stale_schema_is_refreshed_when_its_game_is_checked_again_and_updates_other_profiles_later(
    client, factory, steam_fake, monkeypatch
):
    one, _ = new_profile(client)
    two = other_profile(factory)
    define(steam_fake)
    steam_sync(factory, one, owned(minutes=60), monkeypatch)
    steam_sync(factory, two, owned(minutes=60), monkeypatch)
    with factory() as db:
        db.get(SteamAppSchema, "10").fetched_at = utcnow() - timedelta(days=90)
        db.commit()
    steam_fake.percents["10"][0]["percent"] = 10
    steam_fake.schema["10"][0]["displayName"] = "Renamed"
    steam_sync(factory, one, owned(minutes=60), monkeypatch)
    assert steam_fake.count("schema") == 1  # playtime unchanged: no check, so no refresh
    steam_sync(factory, one, owned(minutes=90), monkeypatch)
    assert steam_fake.count("schema") == 2
    assert rows(factory, one)["A"].rarity == 10.0 and rows(factory, one)["A"].name == "Renamed"
    assert rows(factory, two)["A"].name == "First Steps"  # the other profile follows when its game is checked
    steam_sync(factory, two, owned(minutes=90), monkeypatch)
    assert steam_fake.count("schema") == 2 and rows(factory, two)["A"].name == "Renamed"  # fresh again


def test_failing_trophy_lists_are_retried_after_a_day_and_do_not_block_the_others(client, factory, fake, monkeypatch):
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
    status, summary, _ = psn_run_sync(client, factory, h)
    assert status == "completed" and summary["achievements_failed"] == 3 and summary["achievements_checked"] == 0
    _, summary, _ = psn_run_sync(client, factory, h)  # the failing three are left alone: the others get through
    assert summary["achievements_failed"] == 0 and summary["achievements_checked"] == 2
    assert {k for k, _ in lists(factory, pid, "psn")} == {"trophy:NPWR1_00", "trophy:NPWR2_00"}
    with factory() as db:
        marks = db.get(PSNLibraryItem, (pid, "trophy:NPWR5_00")).raw_data["trophy_failures"]["NPWR5_00"]
        assert marks.keys() == {"retry_at"}  # a fixed day, no count
        assert timedelta(hours=23) < datetime.fromisoformat(marks["retry_at"]) - utcnow() <= timedelta(days=1)
    clear_psn_backoff(factory, pid)
    fake.trophy_list_fails = set()
    _, summary, _ = psn_run_sync(client, factory, h)
    assert summary["achievements_checked"] == 3
    with factory() as db:
        assert db.get(PSNLibraryItem, (pid, "trophy:NPWR5_00")).raw_data["trophy_failures"] == {}


def test_a_trophy_list_that_moves_between_items_takes_its_rows_and_marker_along(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    fake.titles.append(
        {"titleId": "PPSA2", "name": "Game Two", "category": "ps5_native_game", "playDuration": "PT1H", "concept": {"id": 2},
         "playCount": 1, "firstPlayedDateTime": "2024-01-01T10:00:00Z", "lastPlayedDateTime": "2024-02-01T10:00:00Z"}
    )  # fmt: skip
    psn_run_sync(client, factory, h)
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
    psn_run_sync(client, factory, h)
    assert lists(factory, pid, "psn") == {("concept:1", "NPWR1_00")}
    with factory() as db:
        two = db.get(PSNLibraryItem, (pid, "concept:2"))
        assert "NPWR1_00" not in (two.raw_data.get("trophy_markers") or {})
        assert "NPWR1_00" not in (two.raw_data.get("trophy_failures") or {})
        assert "NPWR1_00" in db.get(PSNLibraryItem, (pid, "concept:1")).raw_data["trophy_markers"]


def test_rows_of_a_list_the_item_no_longer_has_are_dropped(client, factory, fake, monkeypatch):
    pid, h = psn_setup(client, factory, fake, monkeypatch)
    put(factory, pid, [ach("9", "Old list trophy")], store="psn", key="concept:1", game_key="NPWR0_00")
    psn_run_sync(client, factory, h)
    with factory() as db:
        keys = {(r.item_key, r.game_key) for r in db.scalars(select(Achievement).where(Achievement.store == "psn"))}
    assert keys == {("concept:1", "NPWR1_00")}


def test_a_steam_sync_in_one_item_steps_equals_an_unlimited_sync(client, factory, steam_fake, monkeypatch):
    pid, _ = new_profile(client)
    apps = [
        {"appid": str(app), "name": name, "playtime_forever": 60 + app}
        for app, name in (
            (10, "Hades"),
            (20, "Celeste"),
            (30, "Steamworks Common Redistributables"),
            (40, "Mystery"),
            (70, "Tunic"),
            (80, "Gone Game"),
        )
    ]
    for app in ("10", "20", "70"):
        define(steam_fake, app)
    steam_fake.player["40"] = []
    monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (apps, len(apps)))
    monkeypatch.setattr(steam, "fetch_wishlist", lambda _creds: [{"appid": "50", "priority": 1}, {"appid": "60"}])
    igdb_ids = {"10": 1, "20": 2, "50": 5, "70": 7, "80": 8}
    monkeypatch.setattr(
        igdb_module, "external_game_map", lambda _db, ids, _source: {a: igdb_ids[a] for a in ids if a in igdb_ids}
    )
    monkeypatch.setattr(
        igdb_module,
        "get_games_by_ids",
        lambda _db, ids: [{"id": i, "name": f"Game {i}", "game_type": 0} for i in ids],
    )
    monkeypatch.setattr(igdb_module, "search_games", lambda *_, **__: [])
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)
    failing_apps: set[str] = set()
    read_player = steam.fetch_player_achievements

    def fetch_or_fail(creds, app_id):
        if app_id in failing_apps:
            raise steam.SteamError("Steam is busy")
        return read_player(creds, app_id)

    monkeypatch.setattr(steam, "fetch_player_achievements", fetch_or_fail)

    first_apps = list(apps)

    def set_store(changed):
        apps[:] = (
            [{**app, "playtime_forever": app["playtime_forever"] + 5} for app in first_apps if app["appid"] != "80"]
            if changed
            else first_apps
        )
        failing_apps.clear()
        if changed:
            failing_apps.update({"10", "20", "40"})  # three in a row: the streak spans steps of one item

    assert_resumed_sync_equals_one_run(factory, "steam", pid, set_store, SteamLibraryItem, SteamWishlistItem)
