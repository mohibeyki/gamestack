"""A game without achievements counts as platinumed, but only when a store said so for sure."""

import sqlite3

from app.models import GOGLibraryItem, PSNLibraryItem, SteamLibraryItem
from tests.helpers import new_profile, utc
from tests.test_completion import on_board, psn_list, steam_list
from tests.test_migrations import alembic


def steam_none(factory, pid, igdb_id, app="570", *, none=True, app_type="game"):
    """A matched Steam item; `none` is the flag the sync sets on Steam's definitive answer."""
    with factory() as db:
        db.add(
            SteamLibraryItem(
                profile_id=pid, app_id=app, source_title=f"App {app}", igdb_id=igdb_id, playtime_forever=600,
                no_achievements=none, app_type=app_type, raw_data={},
            )
        )  # fmt: skip
        db.commit()


def card(client, headers, igdb_id):
    cards = [c for column in client.get("/api/v1/board", headers=headers).json()["columns"] for c in column["cards"]]
    return next(c for c in cards if c["igdb_id"] == igdb_id)


def test_a_steam_game_with_the_none_flag_is_a_full_platinum_card(client, factory):
    pid, h = new_profile(client)
    on_board(factory, pid, 1, "Dota 2")
    steam_none(factory, pid, 1)
    c = card(client, h, 1)
    assert (c["platinum"], c["no_achievements"], c["achievement_percent"]) == (True, True, 100)


def test_nothing_but_the_definitive_flag_counts(client, factory):
    pid, h = new_profile(client)
    for igdb_id, name in enumerate(["Unchecked", "Unsynced GOG", "PSN without list", "Manual", "Dlc app"], 1):
        on_board(factory, pid, igdb_id, name)
    steam_none(factory, pid, 1, "1", none=False)  # private, failed, unclear or not synced yet: the flag stays off
    with factory() as db:
        db.add(GOGLibraryItem(profile_id=pid, product_id="g", source_title="G", igdb_id=2, raw_data={}))
        db.add(PSNLibraryItem(profile_id=pid, title_id="T3", source_title="P", igdb_id=3))
        db.commit()
    steam_none(factory, pid, 5, "5", app_type="dlc")
    for igdb_id in range(1, 6):
        c = card(client, h, igdb_id)
        assert (c["platinum"], c["no_achievements"], c["achievement_percent"]) == (False, False, None), igdb_id


def test_a_store_with_a_list_makes_the_normal_rules_apply(client, factory):
    pid, h = new_profile(client)
    on_board(factory, pid, 1, "Both")
    steam_none(factory, pid, 1)
    psn_list(factory, pid, 1, "NPWR1", [("p", None, "platinum", 1.0), ("b", utc(2026, 1, 1), "bronze", 50.0)])
    c = card(client, h, 1)
    assert (c["platinum"], c["no_achievements"], c["achievement_percent"]) == (False, False, 50)
    achievements = client.get("/api/v1/games/1/achievements", headers=h).json()
    assert achievements["no_achievements"] is False and len(achievements["stores"]) == 1
    on_board(factory, pid, 2, "Both and platinum")
    steam_none(factory, pid, 2, "571")
    psn_list(factory, pid, 2, "NPWR2", [("p", utc(2026, 2, 1), "platinum", 1.0)])
    assert card(client, h, 2)["platinum"] is True and card(client, h, 2)["no_achievements"] is False


def test_game_page_flag_follows_the_rule(client, factory):
    pid, h = new_profile(client)
    on_board(factory, pid, 1, "Dota 2")
    steam_none(factory, pid, 1)
    assert client.get("/api/v1/games/1/achievements", headers=h).json() == {
        "igdb_id": 1, "no_achievements": True, "stores": []
    }  # fmt: skip


def test_trophy_case_counts_them_after_the_dated_entries(client, factory):
    pid, h = new_profile(client)
    on_board(factory, pid, 1, "Zed")
    on_board(factory, pid, 2, "Dota 2")
    on_board(factory, pid, 3, "Alpha")
    steam_none(factory, pid, 2)
    steam_none(factory, pid, 1, "571")
    steam_list(factory, pid, 3, "10", [("a", utc(2026, 1, 1), 5.0, False)])
    body = client.get("/api/v1/completion", headers=h).json()
    assert [(e["game_name"], e["kind"], e["no_achievements"], e["earned_at"] is None) for e in body["trophy_case"]] == [
        ("Alpha", "mastered", False, False),
        ("Dota 2", "platinum", True, True),
        ("Zed", "platinum", True, True),
    ]
    assert body["trophy_case"][1]["total"] == 0
    assert body["trophy_case"][1]["store"] == "steam" and body["trophy_case"][1]["game_key"] == "570"
    assert body["totals"]["platinum"] == 2 and body["totals"]["mastered"] == 1
    assert body["totals"]["by_year"] == [{"year": 2026, "count": 1}]  # no date, no year


def test_badges_goals_stats_and_targets_include_them(client, factory):
    pid, h = new_profile(client)
    on_board(factory, pid, 1, "Dota 2", target="complete")
    on_board(factory, pid, 2, "Plain")
    steam_none(factory, pid, 1)
    badges = {b["id"]: b for b in client.get("/api/v1/badges", headers=h).json()["badges"]}
    assert badges["platinum"]["value"] == 1 and badges["platinum"]["tier"] == 1
    assert badges["platinum"]["earned"][0]["earned_at"] is None
    assert client.get("/api/v1/stats", headers=h).json()["perfect_count"] == 1
    assert client.get("/api/v1/goals", headers=h).json()["platinums"]["done"] == 0  # undated: no year to credit
    [target] = client.get("/api/v1/completion", headers=h).json()["targets"]
    assert target["met"] is True and target["progress"] == 100


def test_hidden_and_removed_games_stay_excluded(client, factory):
    pid, h = new_profile(client)
    on_board(factory, pid, 1, "Dota 2")
    steam_none(factory, pid, 1)
    cid = card(client, h, 1)["id"]
    assert client.patch(f"/api/v1/cards/{cid}", json={"hidden": True}).status_code == 200
    assert client.get("/api/v1/completion", headers=h).json()["trophy_case"] == []
    assert client.get("/api/v1/stats", headers=h).json()["perfect_count"] == 0
    assert {b["id"]: b for b in client.get("/api/v1/badges", headers=h).json()["badges"]}["platinum"]["value"] == 0
    hidden = client.get("/api/v1/board", headers=h).json()["hidden"]
    assert hidden[0]["no_achievements"] is True  # the Hidden tab still shows it as it is


def test_migration_adds_the_flag_and_queues_unflagged_games_for_one_more_check(tmp_path):
    db_file = tmp_path / "none.db"
    alembic(db_file, "upgrade", "0028_hidden_cards")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id, created_at) VALUES (1, '2026-01-01')")
        for app, total, marker in (("570", None, 60), ("10", 5, 60), ("20", None, None)):
            con.execute(
                "INSERT INTO steam_library_items (profile_id,app_id,source_title,playtime_forever,achievements_playtime,"
                "achievements_total,app_type,first_seen_at,last_seen_at,updated_at,raw_data) "
                "VALUES (1,?,'x',60,?,?,'game','2026-01-01','2026-01-01','2026-01-01','{}')",
                (app, marker, total),
            )
    alembic(db_file, "upgrade", "0029_steam_no_achievements")
    with sqlite3.connect(db_file) as con:
        rows = con.execute("SELECT app_id, no_achievements, achievements_playtime FROM steam_library_items").fetchall()
        assert sorted(rows) == [("10", 0, 60), ("20", 0, None), ("570", 0, None)]
    alembic(db_file, "downgrade", "0028_hidden_cards")
    with sqlite3.connect(db_file) as con:
        assert "no_achievements" not in [r[1] for r in con.execute("PRAGMA table_info(steam_library_items)")]
        assert con.execute("SELECT count(*) FROM steam_library_items").fetchone() == (3,)
