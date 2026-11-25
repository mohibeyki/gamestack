# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""Steam wishlist: fetching, matching, adding to the Wishlist status, the per-profile toggle and the migration."""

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
from app.models import (
    BoardCard,
    BoardColumn,
    IGDBGame,
    Profile,
    SteamLibraryItem,
    SteamWishlistItem,
    SyncRun,
)
from app.steam import SteamError, fetch_wishlist
from tests.test_mvp import client, session_factory  # noqa: F401  (fixtures)

BACKEND = Path(__file__).resolve().parents[1]
CREDS = {"api_key": "k", "steam_id": "76561198000000000", "import_wishlist": True}


def reply(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("GET", "https://steam.test"))


def wish(appid, priority=0, added=1700000000):
    return {"appid": appid, "priority": priority, "date_added": added}


# --- fetching ---------------------------------------------------------------------------------------------


def test_fetch_wishlist_sends_steamid_and_key_and_dedupes(monkeypatch):
    seen = {}

    def fake_get(url, params=None, **_):
        seen.update(url=url, params=params)
        return reply(200, {"response": {"items": [wish(10), wish(10), wish(20), {"priority": 1}, "junk"]}})

    monkeypatch.setattr(steam.httpx, "get", fake_get)
    items = fetch_wishlist(CREDS)
    assert [item["appid"] for item in items] == [10, 20]
    assert seen["url"].endswith("/IWishlistService/GetWishlist/v1/")
    assert seen["params"] == {"steamid": CREDS["steam_id"], "key": "k"}


def test_fetch_wishlist_needs_no_key(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        steam.httpx, "get", lambda url, params=None, **_: seen.update(params=params) or reply(200, {"response": {}})
    )
    assert fetch_wishlist({"api_key": "", "steam_id": "1"}) == []  # an empty object is an empty wishlist
    assert seen["params"] == {"steamid": "1"}


@pytest.mark.parametrize("response", [reply(403, {}), reply(500, {}), reply(200, {"nope": 1}), reply(200, [])])
def test_fetch_wishlist_failures_raise(monkeypatch, response):
    monkeypatch.setattr(steam.httpx, "get", lambda *a, **k: response)
    with pytest.raises(SteamError):
        fetch_wishlist(CREDS)


def test_fetch_wishlist_private_profile_message(monkeypatch):
    monkeypatch.setattr(steam.httpx, "get", lambda *a, **k: reply(403, {}))
    with pytest.raises(SteamError, match="public"):
        fetch_wishlist(CREDS)


# --- sync -------------------------------------------------------------------------------------------------


def make_profile(db, name="Me", columns=("Wishlist", "Owned")):
    user = Profile(name=name, name_key=name.casefold())
    db.add(user)
    db.flush()
    cols = {}
    for i, column in enumerate(columns, 1):
        cols[column] = BoardColumn(profile_id=user.id, name=column, position=i * 1024)
        db.add(cols[column])
    db.flush()
    return user.id, cols


def run_sync(db, uid, monkeypatch, *, wishlist, owned=(), creds=None, igdb_map=None, games=None):
    """One Steam sync with everything external mocked. `wishlist` is a list, or an exception to raise."""
    run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
    db.add(run)
    db.commit()
    calls = {"wishlist": 0, "maps": []}

    def fake_wishlist(_creds):
        calls["wishlist"] += 1
        if isinstance(wishlist, Exception):
            raise wishlist
        return wishlist

    def fake_map(_db, _uid, app_ids, _source):
        calls["maps"].append(list(app_ids))
        return {app_id: (igdb_map or {})[app_id] for app_id in app_ids if app_id in (igdb_map or {})}

    monkeypatch.setattr(steam, "credentials_for", lambda *_: creds or CREDS)
    monkeypatch.setattr(steam, "_fetch_owned", lambda *_: (list(owned), len(owned)))
    monkeypatch.setattr(steam, "fetch_wishlist", fake_wishlist)
    monkeypatch.setattr(igdb_module, "external_game_map", fake_map)
    monkeypatch.setattr(
        igdb_module,
        "get_games_by_ids",
        lambda _db, _uid, ids: [{"id": i, "name": (games or {}).get(i, f"Game {i}"), "game_type": 0} for i in ids],
    )
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)
    steam.run_sync(db, run.id)
    db.expire_all()
    return db.get(SyncRun, run.id), calls


def card_column(db, uid, igdb_id):
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == uid, BoardCard.igdb_id == igdb_id))
    return db.get(BoardColumn, card.column_id).name if card else None


def test_wishlist_games_are_added_to_wishlist_and_counted(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run, calls = run_sync(
            db, uid, monkeypatch, wishlist=[wish(10, 2), wish(20), wish(30)], igdb_map={"10": 501, "20": 502}
        )
        assert run.status == "completed"
        summary = run.summary
        assert (summary["wishlist_items"], summary["wishlist_matched"], summary["wishlist_unmatched"]) == (3, 2, 1)
        assert (summary["wishlist_added"], summary["wishlist_in_library"]) == (2, 0)
        assert summary["skipped_sources"] == []
        assert card_column(db, uid, 501) == "Wishlist" and card_column(db, uid, 502) == "Wishlist"
        rows = {r.app_id: r for r in db.scalars(select(SteamWishlistItem).where(SteamWishlistItem.profile_id == uid))}
        assert set(rows) == {"10", "20", "30"}
        assert rows["10"].igdb_id == 501 and rows["10"].priority == 2 and rows["10"].date_added is not None
        assert rows["30"].igdb_id is None
        # Wishlisted games are not owned: no library rows, so nothing lands in "Unmatched titles".
        assert db.scalars(select(SteamLibraryItem)).all() == []
        assert summary["unmatched"] == 0


def test_games_already_in_the_library_are_never_moved(session_factory, monkeypatch):
    with session_factory() as db:
        uid, cols = make_profile(db)
        db.add(IGDBGame(igdb_id=501, name="Kept", raw_data={}))
        db.flush()
        db.add(BoardCard(profile_id=uid, igdb_id=501, column_id=cols["Owned"].id, position=1024))
        db.commit()
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        assert run.summary["wishlist_added"] == 0 and run.summary["wishlist_in_library"] == 1
        assert card_column(db, uid, 501) == "Owned"
        assert len(db.scalars(select(BoardCard)).all()) == 1


def test_leaving_the_wishlist_removes_the_row_but_keeps_the_card(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run_sync(db, uid, monkeypatch, wishlist=[wish(10), wish(20)], igdb_map={"10": 501, "20": 502})
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[wish(20)], igdb_map={"10": 501, "20": 502})
        assert run.summary["wishlist_items"] == 1 and run.summary["wishlist_added"] == 0
        assert {r.app_id for r in db.scalars(select(SteamWishlistItem))} == {"20"}
        assert card_column(db, uid, 501) == "Wishlist"  # the card stays


def test_a_card_moved_by_the_user_is_not_moved_back(session_factory, monkeypatch):
    with session_factory() as db:
        uid, cols = make_profile(db)
        run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        db.scalar(select(BoardCard)).column_id = cols["Owned"].id
        db.commit()
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        assert run.summary["wishlist_added"] == 0
        assert card_column(db, uid, 501) == "Owned"


def test_apps_already_owned_are_ignored(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run, calls = run_sync(
            db,
            uid,
            monkeypatch,
            wishlist=[wish(10), wish(20)],
            owned=[{"appid": 10, "name": "Mine", "playtime_forever": 5}],
            igdb_map={"10": 501, "20": 502},
        )
        assert run.summary["wishlist_items"] == 1
        assert calls["maps"][-1] == ["20"]
        assert card_column(db, uid, 502) == "Wishlist"


def test_matching_is_batched_and_already_matched_rows_are_not_asked_again(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        _, calls = run_sync(db, uid, monkeypatch, wishlist=[wish(10), wish(20), wish(30)], igdb_map={"10": 501})
        wishlist_calls = [m for m in calls["maps"] if set(m) & {"10", "20", "30"}]
        assert wishlist_calls == [["10", "20", "30"]]
        _, calls = run_sync(db, uid, monkeypatch, wishlist=[wish(10), wish(20), wish(30)], igdb_map={"10": 501})
        assert [m for m in calls["maps"] if set(m) & {"10", "20", "30"}] == [["20", "30"]]  # only the unmatched


def test_toggle_off_skips_the_wishlist(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run, calls = run_sync(
            db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501}, creds={**CREDS, "import_wishlist": False}
        )
        assert run.status == "completed" and calls["wishlist"] == 0
        assert "wishlist_items" not in run.summary
        assert db.scalars(select(BoardCard)).all() == []


def test_a_wishlist_failure_does_not_fail_the_sync(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run, _ = run_sync(
            db,
            uid,
            monkeypatch,
            wishlist=SteamError("Steam Web API returned HTTP 403; check that your Steam profile is public"),
            owned=[{"appid": 5, "name": "Owned Game", "playtime_forever": 1}],
        )
        assert run.status == "completed"
        assert run.summary["steam_items"] == 1
        assert [s["source"] for s in run.summary["skipped_sources"]] == ["wishlist"]
        assert "public" in run.summary["skipped_sources"][0]["error"]


def test_an_igdb_failure_while_matching_is_a_skipped_source(session_factory, monkeypatch):
    from app.igdb import IGDBError

    with session_factory() as db:
        uid, _ = make_profile(db)

        def boom(*_):
            raise IGDBError("IGDB is down")

        run_sync(db, uid, monkeypatch, wishlist=[], igdb_map={})  # warm: nothing
        monkeypatch.setattr(igdb_module, "external_game_map", boom)
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        monkeypatch.setattr(steam, "fetch_wishlist", lambda _c: [wish(10)])
        monkeypatch.setattr(steam, "_fetch_owned", lambda *_: ([], 0))
        monkeypatch.setattr(steam, "credentials_for", lambda *_: CREDS)
        steam.run_sync(db, run.id)
        db.expire_all()
        done = db.get(SyncRun, run.id)
        assert done.status == "completed"
        assert done.summary["skipped_sources"] == [{"source": "wishlist", "error": "IGDB is down"}]
        # No half-filled wishlist figures: they are reported only when the whole step finished.
        assert not any(key.startswith("wishlist_") for key in done.summary)
        # The wishlist itself was stored before matching failed, ready for the next sync.
        assert [r.app_id for r in db.scalars(select(SteamWishlistItem))] == ["10"]


def test_without_a_wishlist_status_nothing_is_added_and_it_is_reported(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db, columns=("Owned",))
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        assert run.status == "completed" and run.summary["wishlist_added"] == 0
        assert run.summary["skipped_sources"][0]["source"] == "wishlist"
        assert db.scalars(select(BoardCard)).all() == []
        assert [c.name for c in db.scalars(select(BoardColumn))] == ["Owned"]  # no status was invented


def test_wishlist_status_is_found_case_insensitively(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db, columns=("WISHLIST", "Owned"))
        run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        assert card_column(db, uid, 501) == "WISHLIST"


def test_dlc_on_the_wishlist_gets_no_card(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        monkeypatch.setattr(steam, "is_dlc", lambda game: game.igdb_id == 502)
        run_sync(db, uid, monkeypatch, wishlist=[wish(10), wish(20)], igdb_map={"10": 501, "20": 502})
        assert card_column(db, uid, 501) == "Wishlist" and card_column(db, uid, 502) is None


def test_profiles_wishlists_are_separate(session_factory, monkeypatch):
    with session_factory() as db:
        alice, _ = make_profile(db, "Alice")
        bob, _ = make_profile(db, "Bob")
        run_sync(db, alice, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        run, _ = run_sync(db, bob, monkeypatch, wishlist=[wish(20)], igdb_map={"20": 502})
        assert run.summary["wishlist_items"] == 1
        assert {(r.profile_id, r.app_id) for r in db.scalars(select(SteamWishlistItem))} == {(alice, "10"), (bob, "20")}
        assert card_column(db, alice, 502) is None and card_column(db, bob, 501) is None


def test_deleting_a_profile_removes_its_wishlist(client, session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
    assert client.delete(f"/api/v1/profiles/{uid}").status_code == 204
    with session_factory() as db:
        assert db.scalars(select(SteamWishlistItem)).all() == []


# --- the per-profile setting --------------------------------------------------------------------------------


def new_profile(client, name):
    created = client.post("/api/v1/profiles", json={"name": name}).json()
    return {"X-Gamestack-Profile": str(created["id"])}


def test_import_wishlist_setting_defaults_on_and_is_per_profile(client):
    alice, bob = new_profile(client, "Alice"), new_profile(client, "Bob")
    assert client.get("/api/v1/integrations", headers=alice).json()["steam"]["import_wishlist"] is True
    response = client.put("/api/v1/integrations/steam/settings", json={"import_wishlist": False}, headers=alice)
    assert response.status_code == 200 and response.json() == {"import_wishlist": False}
    assert client.get("/api/v1/integrations", headers=alice).json()["steam"]["import_wishlist"] is False
    assert client.get("/api/v1/integrations", headers=bob).json()["steam"]["import_wishlist"] is True


def test_saving_steam_credentials_keeps_the_wishlist_setting(client):
    alice = new_profile(client, "Alice")
    client.put("/api/v1/integrations/steam/settings", json={"import_wishlist": False}, headers=alice)
    saved = client.put(
        "/api/v1/integrations/steam", json={"api_key": "k", "steam_id": "76561198000000000"}, headers=alice
    )
    assert saved.status_code == 200
    status = client.get("/api/v1/integrations", headers=alice).json()["steam"]
    assert status["import_wishlist"] is False and status["configured"] is True
    # ...and the settings call keeps the credentials.
    client.put("/api/v1/integrations/steam/settings", json={"import_wishlist": True}, headers=alice)
    status = client.get("/api/v1/integrations", headers=alice).json()["steam"]
    assert status["import_wishlist"] is True and status["configured"] is True


def test_settings_need_a_profile_and_an_empty_body_changes_nothing(client):
    assert client.put("/api/v1/integrations/steam/settings", json={"import_wishlist": False}).status_code == 401
    alice = new_profile(client, "Alice")
    assert client.put("/api/v1/integrations/steam/settings", json={}, headers=alice).json() == {"import_wishlist": True}


# --- migration --------------------------------------------------------------------------------------------


def test_migration_0014_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0013_playtime_snapshots")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        table = "steam_wishlist_items"
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns(table)},
            sorted((i["name"], tuple(i["column_names"])) for i in insp.get_indexes(table)),
            insp.get_pk_constraint(table)["constrained_columns"],
            sorted(
                (f["constrained_columns"], f["referred_table"], f["options"].get("ondelete"))
                for f in insp.get_foreign_keys(table)
            ),
        )

    assert shape(migrated) == shape(fresh)
    with sqlite3.connect(db_file) as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO steam_wishlist_items (profile_id,app_id,first_seen_at,last_seen_at)"
            " VALUES (1,'10','2026-01-01','2026-01-01')"
        )
        con.execute("DELETE FROM profiles")
        assert con.execute("SELECT COUNT(*) FROM steam_wishlist_items").fetchone() == (0,)
    alembic("downgrade", "0013_playtime_snapshots")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='steam_wishlist_items'").fetchone()


def test_buying_a_wishlisted_game_moves_it_to_owned(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        assert card_column(db, uid, 501) == "Wishlist"
        owned = [{"appid": 10, "name": "Game 501", "playtime_forever": 0}]
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[], owned=owned, igdb_map={"10": 501})
        assert run.status == "completed"
        assert card_column(db, uid, 501) == "Owned"
        # A user who moves it back is not overridden: the game is matched already, so it is not re-attached.
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 501))
        card.column_id = db.scalar(select(BoardColumn.id).where(BoardColumn.name == "Wishlist"))
        db.commit()
        run_sync(db, uid, monkeypatch, wishlist=[], owned=owned, igdb_map={"10": 501})
        assert card_column(db, uid, 501) == "Wishlist"


def test_buying_a_wishlisted_game_with_every_achievement_goes_to_completed(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db, columns=("wishlist", "Owned", "Completed"))
        run_sync(db, uid, monkeypatch, wishlist=[wish(10)], igdb_map={"10": 501})
        db.add(
            SteamLibraryItem(
                profile_id=uid, app_id="10", source_title="Game 501", achievements_total=5, achievements_earned=5
            )
        )
        db.commit()
        run_sync(db, uid, monkeypatch, wishlist=[], owned=[{"appid": 10, "name": "Game 501"}], igdb_map={"10": 501})
        assert card_column(db, uid, 501) == "Completed"


def test_other_statuses_are_left_alone_when_a_game_is_attached(session_factory):
    from app.board import ensure_card

    with session_factory() as db:
        uid, cols = make_profile(db, columns=("Wishlist", "Owned", "Playlist"))
        for igdb_id in (1, 2):
            db.add(IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={}))
        db.flush()
        db.add(BoardCard(profile_id=uid, igdb_id=1, column_id=cols["Playlist"].id, position=1024))
        db.add(BoardCard(profile_id=uid, igdb_id=2, column_id=cols["Wishlist"].id, position=1024))
        db.add(BoardCard(profile_id=uid, igdb_id=3, column_id=cols["Owned"].id, position=1024))
        db.add(IGDBGame(igdb_id=3, name="G3", raw_data={}))
        db.flush()
        ensure_card(db, uid, db.get(IGDBGame, 1), default_column="owned", promote_wishlist=True)
        ensure_card(db, uid, db.get(IGDBGame, 2), default_column="owned")  # not promoted without the flag
        assert (card_column(db, uid, 1), card_column(db, uid, 2)) == ("Playlist", "Wishlist")
        ensure_card(db, uid, db.get(IGDBGame, 2), default_column="owned", promote_wishlist=True)
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 2))
        assert card_column(db, uid, 2) == "Owned" and card.position == 2048  # the end, behind game 3


def test_store_matching_promotes_for_psn_and_gog(session_factory):
    from app import psn
    from app.board import ensure_card
    from app.models import PSNLibraryItem

    with session_factory() as db:
        uid, cols = make_profile(db, columns=("Wishlist", "Owned", "Completed"))
        for igdb_id in (1, 2, 3):
            db.add(IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={}))
            db.flush()
            db.add(BoardCard(profile_id=uid, igdb_id=igdb_id, column_id=cols["Wishlist"].id, position=igdb_id * 1024))
        db.flush()
        plain = PSNLibraryItem(profile_id=uid, title_id="2", source_title="G2")
        platinum = PSNLibraryItem(profile_id=uid, title_id="3", source_title="G3", platinum=True)
        ensure_card(db, uid, db.get(IGDBGame, 1), default_column="owned", promote_wishlist=True)  # GOG
        for row, igdb_id in ((plain, 2), (platinum, 3)):
            ensure_card(
                db, uid, db.get(IGDBGame, igdb_id), default_column=psn._default_column(row), promote_wishlist=True
            )
        assert [card_column(db, uid, i) for i in (1, 2, 3)] == ["Owned", "Owned", "Completed"]


def test_credential_updates_do_not_lose_a_concurrent_change(client, session_factory):
    from app.integrations import credentials_for, merge_credentials, save_credentials

    with session_factory() as db:
        uid, _ = make_profile(db)
        save_credentials(db, uid, "steam", {"steam_id": "1", "import_wishlist": True})
        with session_factory() as other:
            stale = credentials_for(db, uid, "steam")  # this session now holds the row
            assert stale["import_wishlist"] is True
            merge_credentials(other, uid, "steam", {"import_wishlist": False})
        merge_credentials(db, uid, "steam", {"extra": "x"})  # must start from the other session's write
        final = credentials_for(db, uid, "steam")
        assert final["import_wishlist"] is False and final["steam_id"] == "1"
