from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import MetaData, Table, create_engine, insert, select

from app import ephemeral, library, matching, purge, runs, xbox
from app.board import ensure_card
from app.config import get_settings
from app.database import SessionLocal
from app.integrations import credentials_for, save_credentials
from app.models import (
    Achievement,
    BoardCard,
    BoardColumn,
    DismissedGame,
    GogAccount,
    IGDBGame,
    NintendoAccount,
    PlaytimeSnapshot,
    PsnAccount,
    PSNLibraryItem,
    SteamAccount,
    SteamWishlistItem,
    SyncRun,
    XboxAccount,
)
from app.rematch import rematch_game
from app.runs import Phase, SyncSpec
from app.stores import STORES, STORES_BY_NAME
from tests.fakes import gog_connect, gog_fake_igdb, gog_run_sync, product
from tests.helpers import alembic, new_profile, profile_of, queue_run, xbox_sign_in
from tests.test_mcp import ok
from tests.test_nintendo import Nintendo
from tests.test_nintendo import connect as nintendo_connect

STORE_NAMES = [store.name for store in STORES]
MANUAL_STORES = ["psn", "gog", "nintendo"]
ACCOUNTS = {
    "steam": (SteamAccount, {"steam_id": "76561198000000001", "persona_name": "One"}),
    "psn": (PsnAccount, {"psn_account_id": "1111111111111111111", "online_id": "PlayerOne"}),
    "gog": (GogAccount, {"gog_user_id": "900", "username": "galaxy_fan"}),
    "nintendo": (NintendoAccount, {"nintendo_account_id": "NINTENDOACCOUNT1", "nickname": "Mohi"}),
    "xbox": (XboxAccount, {"xuid": "2535400000000001", "gamertag": "MasterChief"}),
}
STATUSES = ("Wishlist", "Owned", "Playing", "Completed")


def disconnect(client, store):
    path = f"/api/auth/{store}" if store in ("steam", "xbox") else f"/api/v1/integrations/{store}"
    response = client.delete(path)
    assert response.status_code == 204, response.text


def add_game(db, igdb_id):
    if not db.get(IGDBGame, igdb_id):
        db.add(IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", raw_data={}))
        db.flush()
    return db.get(IGDBGame, igdb_id)


def add_item(db, profile_id, store, igdb_id, **fields):
    key = STORES_BY_NAME[store].key
    add_game(db, igdb_id)
    db.add(
        STORES_BY_NAME[store].model(
            profile_id=profile_id, igdb_id=igdb_id, source_title=f"Game {igdb_id}", **{key: str(igdb_id)}, **fields
        )
    )
    db.flush()


def add_card(db, profile_id, igdb_id, status="Owned", **fields):
    column = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == profile_id, BoardColumn.name == status))
    add_game(db, igdb_id)
    fields.setdefault("added_by_sync", True)
    db.add(BoardCard(profile_id=profile_id, igdb_id=igdb_id, column_id=column.id, position=igdb_id, **fields))
    db.flush()


def connect_store(db, user_id, profile_id, store):
    if user_id is not None:
        model, fields = ACCOUNTS[store]
        suffix = str(profile_id)
        key = next(iter(fields))
        db.add(model(user_id=user_id, **{**fields, key: fields[key][: -len(suffix)] + suffix}))
    save_credentials(db, profile_id, store, {"refresh_token": "r", "session_token": "s"}, commit=False)
    db.add(SyncRun(profile_id=profile_id, platform=store, status="completed", summary={}))
    db.add(Achievement(profile_id=profile_id, store=store, item_key="1", game_key="1", achievement_id="a", name="A"))
    db.add(PlaytimeSnapshot(profile_id=profile_id, store=store, item_key="1", playtime_minutes=5))
    db.flush()


def stored(factory, profile_id, store):
    item = STORES_BY_NAME[store].model
    with factory() as db:
        counts = {
            "items": len(db.scalars(select(item.igdb_id).where(item.profile_id == profile_id)).all()),
            "achievements": len(
                db.scalars(
                    select(Achievement.id).where(Achievement.profile_id == profile_id, Achievement.store == store)
                ).all()
            ),
            "snapshots": len(
                db.scalars(
                    select(PlaytimeSnapshot.id).where(
                        PlaytimeSnapshot.profile_id == profile_id, PlaytimeSnapshot.store == store
                    )
                ).all()
            ),
            "runs": len(
                db.scalars(select(SyncRun.id).where(SyncRun.profile_id == profile_id, SyncRun.platform == store)).all()
            ),
        }
    return counts


def cards(factory, profile_id):
    with factory() as db:
        return set(db.scalars(select(BoardCard.igdb_id).where(BoardCard.profile_id == profile_id)))


def library_of(factory, client, store):
    profile_id = profile_of(factory, client)
    with factory() as db:
        user_id = client.get("/api/auth/me").json()["user"]["id"]
        connect_store(db, user_id, profile_id, store)
        db.commit()
    return profile_id


@pytest.mark.parametrize("store", STORE_NAMES)
def test_disconnect_deletes_that_store_of_that_user_only(alice, bob, factory, store):
    other = next(name for name in STORE_NAMES if name != store)
    profiles = []
    for client in (alice, bob):
        profile_id = library_of(factory, client, store)
        with factory() as db:
            connect_store(db, client.get("/api/auth/me").json()["user"]["id"], profile_id, other)
            add_item(db, profile_id, store, 1)
            add_item(db, profile_id, store, 2)
            add_item(db, profile_id, other, 2)
            add_item(db, profile_id, other, 3)
            for igdb_id in (1, 2, 3, 4):
                add_card(db, profile_id, igdb_id)
            db.commit()
        profiles.append(profile_id)
    ephemeral.put(xbox._session_key(profiles[0]), {"cached": True}, 60)

    disconnect(alice, store)

    mine, theirs = profiles
    assert stored(factory, mine, store) == {"items": 0, "achievements": 0, "snapshots": 0, "runs": 0}
    assert cards(factory, mine) == {2, 3, 4}
    assert stored(factory, mine, other) == {"items": 2, "achievements": 1, "snapshots": 1, "runs": 1}
    assert stored(factory, theirs, store) == {"items": 2, "achievements": 1, "snapshots": 1, "runs": 1}
    assert cards(factory, theirs) == {1, 2, 3, 4}
    with factory() as db:
        model = ACCOUNTS[store][0]
        assert len(db.scalars(select(model)).all()) == 1
        assert bool(credentials_for(db, theirs, store))
        if store != "steam":
            assert credentials_for(db, mine, store) == {}
    assert (ephemeral.peek(xbox._session_key(mine)) is None) == (store == "xbox")


@pytest.mark.parametrize(
    "fields",
    [
        {"added_by_sync": False},
        {"notes": "mine"},
        {"user_rating": 3},
        {"finish_date": date(2026, 1, 1)},
        {"target": "100"},
        {"target_price_cents": 999, "status": "Wishlist"},
        {"up_next_position": 1},
        {"hidden": True},
        {"status": "Playing"},
    ],
    ids=lambda fields: next(iter(fields)),
)
def test_a_card_with_something_of_the_users_stays(alice, factory, fields):
    profile_id = library_of(factory, alice, "psn")
    with factory() as db:
        add_item(db, profile_id, "psn", 1)
        add_card(db, profile_id, 1, **fields)
        db.commit()
    disconnect(alice, "psn")
    assert cards(factory, profile_id) == {1}


def test_a_target_price_outside_the_wishlist_does_not_keep_a_card(alice, factory):
    profile_id = library_of(factory, alice, "psn")
    with factory() as db:
        add_item(db, profile_id, "psn", 1)
        add_card(db, profile_id, 1, target_price_cents=999)
        db.commit()
    disconnect(alice, "psn")
    assert cards(factory, profile_id) == set()


def column_id(db, profile_id, status):
    return db.scalar(select(BoardColumn.id).where(BoardColumn.profile_id == profile_id, BoardColumn.name == status))


def local_library_with_a_sync_card(client, factory, status):
    profile_id, headers = new_profile(client)
    with factory() as db:
        connect_store(db, None, profile_id, "psn")
        add_item(db, profile_id, "psn", 1)
        add_card(db, profile_id, 1, status=status)
        card_id = db.scalar(select(BoardCard.id).where(BoardCard.profile_id == profile_id))
        db.commit()
    return profile_id, headers, card_id


def move_one(client, headers, card_id, target, status):
    body = {"target_column_id": target, "stamp_finish": False}
    client.patch(f"/api/v1/cards/{card_id}/move", json=body, headers=headers).raise_for_status()


def move_in_bulk(client, headers, card_id, target, status):
    body = {"card_ids": [card_id], "target_column_id": target, "stamp_finish": False}
    client.post("/api/v1/cards/move", json=body, headers=headers).raise_for_status()


def move_by_mcp(client, headers, card_id, target, status):
    ok("move_games", {"igdb_ids": [1], "status": status, "stamp_finish_date": False})


def move_then_clear_the_date(client, headers, card_id, target, status):
    client.patch(f"/api/v1/cards/{card_id}/move", json={"target_column_id": target}, headers=headers).raise_for_status()
    client.patch(f"/api/v1/cards/{card_id}", json={"finish_date": None}, headers=headers).raise_for_status()


@pytest.mark.parametrize("status", ["Finished", "Completed"])
@pytest.mark.parametrize("move", [move_one, move_in_bulk, move_by_mcp, move_then_clear_the_date])
def test_a_card_the_user_moved_to_a_finished_status_stays(client, factory, move, status):
    profile_id, headers, card_id = local_library_with_a_sync_card(client, factory, "Owned")
    with factory() as db:
        target = column_id(db, profile_id, status)
    move(client, headers, card_id, target, status)
    with factory() as db:
        db.get(BoardCard, card_id).column_id = column_id(db, profile_id, "Completed")
        assert db.get(BoardCard, card_id).finish_date is None
        db.commit()
    client.delete("/api/v1/integrations/psn", headers=headers).raise_for_status()
    assert cards(factory, profile_id) == {1}


def test_a_card_the_sync_moved_to_completed_still_goes(client, factory):
    profile_id, headers, card_id = local_library_with_a_sync_card(client, factory, "Wishlist")
    with factory() as db:
        game = db.get(IGDBGame, 1)
        ensure_card(db, profile_id, game, default_column="completed", promote_wishlist=True, by_sync=True)
        assert db.get(BoardCard, card_id).column_id == column_id(db, profile_id, "Completed")
        db.commit()
    client.delete("/api/v1/integrations/psn", headers=headers).raise_for_status()
    assert cards(factory, profile_id) == set()


@pytest.mark.parametrize("status", ["Wishlist", "Owned", "Completed"])
def test_an_untouched_card_in_a_status_the_sync_sets_goes(alice, factory, status):
    profile_id = library_of(factory, alice, "psn")
    with factory() as db:
        add_item(db, profile_id, "psn", 1)
        add_card(db, profile_id, 1, status=status)
        db.commit()
    disconnect(alice, "psn")
    assert cards(factory, profile_id) == set()


def test_the_steam_wishlist_goes_with_steam_and_keeps_cards_of_other_stores(alice, factory):
    profile_id = library_of(factory, alice, "steam")
    with factory() as db:
        connect_store(db, alice.get("/api/auth/me").json()["user"]["id"], profile_id, "gog")
        for igdb_id in (1, 2):
            add_card(db, profile_id, igdb_id, status="Wishlist")
            db.add(SteamWishlistItem(profile_id=profile_id, app_id=str(igdb_id), igdb_id=igdb_id))
        add_item(db, profile_id, "gog", 2)
        db.commit()
    disconnect(alice, "gog")
    assert cards(factory, profile_id) == {1, 2}
    disconnect(alice, "steam")
    assert cards(factory, profile_id) == set()
    with factory() as db:
        assert db.scalars(select(SteamWishlistItem)).all() == []


def test_a_game_dismissed_by_the_user_stays_dismissed(alice, factory):
    profile_id = library_of(factory, alice, "psn")
    with factory() as db:
        add_item(db, profile_id, "psn", 1)
        db.add(DismissedGame(profile_id=profile_id, igdb_id=1, notes="gone"))
        db.commit()
    disconnect(alice, "psn")
    with factory() as db:
        assert db.get(DismissedGame, (profile_id, 1)).notes == "gone"


@pytest.mark.parametrize("store", MANUAL_STORES)
def test_disconnecting_nothing_deletes_nothing(client, factory, store):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_item(db, profile_id, store, 1)
        add_card(db, profile_id, 1)
        db.commit()
    disconnect(client, store)
    assert stored(factory, profile_id, store)["items"] == 1
    assert cards(factory, profile_id) == {1}


def test_a_failed_disconnect_deletes_nothing(alice, factory, monkeypatch):
    profile_id = library_of(factory, alice, "psn")
    with factory() as db:
        add_item(db, profile_id, "psn", 1)
        add_card(db, profile_id, 1)
        db.commit()

    def broken(*_):
        raise RuntimeError("no")

    monkeypatch.setattr(purge, "_delete_untouched_cards", broken)
    with pytest.raises(RuntimeError):
        disconnect(alice, "psn")
    assert stored(factory, profile_id, "psn") == {"items": 1, "achievements": 1, "snapshots": 1, "runs": 1}
    with factory() as db:
        assert db.scalar(select(PsnAccount.id)) is not None
        assert credentials_for(db, profile_id, "psn")


class Connection:
    def __init__(self, store, client, fake):
        self.store, self.client, self.fake = store, client, fake

    def connect(self, account="one"):
        number = {"one": "1", "two": "2"}[account]
        if self.store == "psn":
            self.fake.account_id = number * 19
            return self.client.put("/api/v1/integrations/psn", json={"npsso": "x" * 64})
        if self.store == "gog":
            self.fake.user_id = number * 10
            return self.client.put("/api/v1/integrations/gog", json={"code": "abcdefghijklmnop"})
        self.fake.sub = f"NINTENDOACCOUNT{number}"
        return nintendo_connect(self.client)

    def fail(self):
        if self.store == "psn":
            self.fake.reject_npsso = True
        elif self.store == "gog":
            self.fake.reject_code = True
        else:
            self.fake.token_status = 401


@pytest.fixture(params=["accounts", "local"])
def mode(request):
    return request.param


@pytest.fixture(params=MANUAL_STORES)
def connection(request, mode, monkeypatch):
    client = request.getfixturevalue("alice" if mode == "accounts" else "client")
    store = request.param
    fake = Nintendo(monkeypatch) if store == "nintendo" else request.getfixturevalue(f"fake_{store}")
    return Connection(store, client, fake)


def connected_library(factory, connection, mode):
    profile_id = profile_of(factory, connection.client) if mode == "accounts" else new_profile(connection.client)[0]
    assert connection.connect().status_code == 200
    with factory() as db:
        add_item(db, profile_id, connection.store, 1)
        add_card(db, profile_id, 1)
        db.add(SyncRun(profile_id=profile_id, platform=connection.store, status="completed", summary={}))
        db.commit()
    return profile_id


def untouched(factory, profile_id, store):
    counts = stored(factory, profile_id, store)
    return counts["items"] == 1 and counts["runs"] == 1 and cards(factory, profile_id) == {1}


def test_connecting_the_same_account_again_keeps_everything(factory, connection, mode):
    profile_id = connected_library(factory, connection, mode)
    with factory() as db:
        creds = credentials_for(db, profile_id, connection.store)
        save_credentials(db, profile_id, connection.store, {**creds, "needs_reconnect": True})
    assert connection.connect().status_code == 200
    assert untouched(factory, profile_id, connection.store)


def test_connecting_a_different_account_starts_clean(factory, connection, mode):
    profile_id = connected_library(factory, connection, mode)
    assert connection.connect("two").status_code == 200
    assert stored(factory, profile_id, connection.store) == {
        "items": 0,
        "achievements": 0,
        "snapshots": 0,
        "runs": 0,
    }
    assert cards(factory, profile_id) == set()
    with factory() as db:
        assert credentials_for(db, profile_id, connection.store)


def test_a_failed_connect_deletes_nothing(factory, connection, mode):
    profile_id = connected_library(factory, connection, mode)
    connection.fail()
    assert connection.connect("two").status_code >= 400
    assert untouched(factory, profile_id, connection.store)


def test_a_switch_that_fails_after_the_purge_is_rolled_back(factory, connection, mode, monkeypatch):
    profile_id = connected_library(factory, connection, mode)

    def broken(*_, **__):
        raise RuntimeError("no")

    monkeypatch.setattr(f"app.{connection.store}.save_credentials", broken)
    with pytest.raises(RuntimeError):
        connection.connect("two")
    assert untouched(factory, profile_id, connection.store)


def test_a_first_link_keeps_the_data_of_an_unknown_account(alice, factory, fake_gog):
    profile_id = profile_of(factory, alice)
    with factory() as db:
        add_item(db, profile_id, "gog", 1)
        add_card(db, profile_id, 1)
        db.commit()
    gog_connect(alice, {})
    assert stored(factory, profile_id, "gog")["items"] == 1
    assert cards(factory, profile_id) == {1}


@pytest.mark.parametrize(
    ("steam_id", "players", "status", "kept"),
    [
        ("76561198000000001", [], 200, True),
        ("76561198000000002", [{"personaname": "Two"}], 200, False),
        ("76561198000000002", [], 502, True),
    ],
    ids=["same", "another", "unknown"],
)
def test_a_new_steam_id_without_sign_in_replaces_the_old_data_only_when_steam_knows_it(
    client, factory, monkeypatch, steam_id, players, status, kept
):
    monkeypatch.setenv("STEAM_API_KEY", "key")
    get_settings.cache_clear()
    monkeypatch.setattr("app.steam._steam_get", lambda *_: {"response": {"players": players}})
    profile_id, _ = new_profile(client)
    client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000001"}).raise_for_status()
    with factory() as db:
        add_item(db, profile_id, "steam", 1)
        add_card(db, profile_id, 1)
        db.commit()
    assert client.put("/api/v1/integrations/steam", json={"steam_id": steam_id}).status_code == status
    assert stored(factory, profile_id, "steam")["items"] == int(kept)
    assert cards(factory, profile_id) == ({1} if kept else set())


def test_signing_in_to_the_same_xbox_account_again_keeps_everything(alice, xbox, factory):
    assert xbox_sign_in(alice, "?link=1").status_code == 302
    profile_id = profile_of(factory, alice)
    with factory() as db:
        add_item(db, profile_id, "xbox", 1)
        add_card(db, profile_id, 1)
        db.commit()
    assert xbox_sign_in(alice, "?link=1").status_code == 302
    assert stored(factory, profile_id, "xbox")["items"] == 1
    assert cards(factory, profile_id) == {1}


def run_a_step(factory, monkeypatch, profile_id, step, store="psn"):
    sync = SyncSpec((), (), (Phase("step", "Step", step),))
    monkeypatch.setitem(STORES_BY_NAME, store, replace(STORES_BY_NAME[store], sync=sync))
    run_id = queue_run(factory, profile_id, platform=store)
    with factory() as db:
        runs.run_sync(db, run_id)
    return run_id


def unlink_now(profile_id, store="psn"):
    with SessionLocal() as db:
        library.lock_library(db, profile_id)
        purge.purge_store(db, profile_id, store)
        db.commit()


def write_item(ctx):
    add_item(ctx.db, ctx.profile_id, "psn", 1)
    ctx.db.commit()


def write_card(ctx):
    ensure_card(ctx.db, ctx.profile_id, ctx.db.get(IGDBGame, 1), by_sync=True)
    ctx.db.commit()


def write_credentials(ctx):
    save_credentials(ctx.db, ctx.profile_id, "psn", {"refresh_token": "old"})


def write_match(ctx):
    row = ctx.db.scalar(select(PSNLibraryItem))
    unlink_now(ctx.profile_id)
    matching.link_match(ctx, row, ctx.db.get(IGDBGame, 1), "exact_title", "owned")


def fail_on_a_deleted_row(ctx):
    raise RuntimeError("the row is gone")


@pytest.mark.parametrize("write", [write_item, write_card, write_credentials, write_match, fail_on_a_deleted_row])
def test_a_running_step_writes_nothing_back_after_a_disconnect(client, factory, monkeypatch, caplog, write):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_game(db, 1)
        db.add(PSNLibraryItem(profile_id=profile_id, title_id="old", source_title="Old"))
        db.commit()
    reached = []

    def step(ctx):
        if write is not write_match:
            unlink_now(ctx.profile_id)
        reached.append(True)
        write(ctx)
        return True

    run_a_step(factory, monkeypatch, profile_id, step)
    assert reached
    with factory() as db:
        assert db.scalars(select(PSNLibraryItem)).all() == []
        assert db.scalars(select(BoardCard)).all() == []
        assert db.scalars(select(SyncRun)).all() == []
        assert credentials_for(db, profile_id, "psn") == {}
    assert "failed" not in caplog.text


def test_a_disconnect_waits_for_a_write_in_flight_and_then_deletes_it(client, factory, monkeypatch):
    profile_id, _ = new_profile(client)
    waited = []

    with ThreadPoolExecutor(1) as pool:

        def step(ctx):
            add_item(ctx.db, ctx.profile_id, "psn", 1)
            purging = pool.submit(unlink_now, ctx.profile_id)
            try:
                purging.result(0.4)
            except TimeoutError:
                waited.append(purging)
            ctx.db.commit()
            waited[0].result(10)
            return True

        run_a_step(factory, monkeypatch, profile_id, step)
    assert waited
    assert stored(factory, profile_id, "psn")["items"] == 0


def test_a_disconnect_during_an_xbox_sign_in_leaves_no_cached_session(alice, xbox, factory, monkeypatch):
    from app import xbox as app_xbox

    assert xbox_sign_in(alice, "?link=1").status_code == 302
    profile_id = profile_of(factory, alice)
    real = app_xbox.xbox_session

    def sign_in_then_unlink(token):
        session = real(token)
        disconnect(alice, "xbox")
        return session

    monkeypatch.setattr(app_xbox, "xbox_session", sign_in_then_unlink)
    run_a_step(factory, monkeypatch, profile_id, lambda ctx: bool(app_xbox._session(ctx.db, profile_id)), "xbox")
    assert ephemeral.peek(app_xbox._session_key(profile_id)) is None


def test_matching_waits_for_the_library_lock(client, factory, monkeypatch):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_game(db, 1)
        db.add(PSNLibraryItem(profile_id=profile_id, title_id="old", source_title="Old"))
        db.commit()
    waited = []

    with ThreadPoolExecutor(1) as pool:

        def hold():
            with SessionLocal() as holder:
                library.lock_library(holder, profile_id)
                yield

        def step(ctx):
            held = hold()
            next(held)
            row = ctx.db.scalar(select(PSNLibraryItem))
            game = ctx.db.get(IGDBGame, 1)
            linking = pool.submit(matching.link_match, ctx, row, game, "exact_title", "owned")
            try:
                linking.result(0.4)
            except TimeoutError:
                waited.append(True)
            held.close()
            linking.result(10)
            return True

        run_a_step(factory, monkeypatch, profile_id, step)
    assert waited


def test_cards_the_sync_makes_go_and_cards_added_by_hand_stay(client, factory, fake_gog, monkeypatch):
    profile_id, _ = new_profile(client)
    gog_connect(client, {})
    gog_fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    fake_gog.products = [product(1, "Alpha"), product(2, "Beta")]
    with factory() as db:
        add_game(db, 2)
        db.commit()
    assert client.post("/api/v1/games", json={"igdb_id": 2}).status_code == 201
    assert gog_run_sync(client, factory, {})[0] == "completed"
    assert cards(factory, profile_id) == {1, 2}
    disconnect(client, "gog")
    assert cards(factory, profile_id) == {2}


def flag(factory, profile_id, igdb_id):
    with factory() as db:
        return db.scalar(
            select(BoardCard.added_by_sync).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == igdb_id)
        )


@pytest.mark.parametrize(
    ("was_sync", "restore", "expected"), [(True, True, True), (True, False, False), (False, True, False)]
)
def test_only_an_undo_brings_back_that_a_sync_added_the_card(client, factory, was_sync, restore, expected):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_card(db, profile_id, 1, added_by_sync=was_sync)
        db.commit()
        card_id = db.scalar(select(BoardCard.id))
    assert client.delete(f"/api/v1/cards/{card_id}").status_code == 204
    assert client.post("/api/v1/games", json={"igdb_id": 1, "restore": restore}).status_code == 201
    assert flag(factory, profile_id, 1) is expected


@pytest.mark.parametrize(("restore", "expected"), [(True, True), (False, False)])
def test_adding_a_game_that_a_sync_added_counts_as_added_by_hand(client, factory, restore, expected):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_card(db, profile_id, 1)
        db.commit()
    assert client.post("/api/v1/games", json={"igdb_id": 1, "restore": restore}).status_code == 201
    assert flag(factory, profile_id, 1) is expected


def change_match(factory, profile_id, old, new):
    with factory() as db:
        rematch_game(db, profile_id, old, add_game(db, new))
        db.commit()


@pytest.mark.parametrize(
    ("moved", "there", "expected"),
    [(True, None, True), (False, None, False), (True, True, True), (True, False, False), (False, True, False)],
)
def test_change_match_and_merges_keep_who_added_the_card(client, factory, moved, there, expected):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_card(db, profile_id, 1, added_by_sync=moved)
        if there is not None:
            add_card(db, profile_id, 2, added_by_sync=there)
        db.commit()
    change_match(factory, profile_id, 1, 2)
    assert flag(factory, profile_id, 2) is expected


def test_change_match_there_and_back_keeps_a_sync_card(client, factory):
    profile_id, _ = new_profile(client)
    with factory() as db:
        add_card(db, profile_id, 1)
        db.commit()
    change_match(factory, profile_id, 1, 2)
    change_match(factory, profile_id, 2, 1)
    assert flag(factory, profile_id, 1) is True


def test_the_migration_marks_only_cards_a_sync_surely_made(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0038_psn_dropped_games")
    engine = create_engine(url)
    with engine.begin() as db:
        metadata = MetaData()

        def add(table_name, **values):
            table = Table(table_name, metadata, autoload_with=db)
            db.execute(insert(table).values(values))

        def when(minute):
            return f"2026-01-01 10:{minute:02d}:00+00"

        add("users", id=1, display_name="A", created_at=when(0))
        add("profiles", id=1, user_id=1, created_at=when(0))
        add("profiles", id=2, user_id=None, created_at=when(0))
        add("board_columns", id=1, profile_id=1, name="Owned", position=1, created_at=when(0))
        runs_by_id = [
            ("steam", "completed", 10, 20),
            ("gog", "completed", 10, 20),
            ("gog", "failed", 22, 24),
            ("gog", "completed", 26, 50),
        ]
        for run, (platform, status, started, finished) in enumerate(runs_by_id, 1):
            add(
                "sync_runs",
                id=run,
                profile_id=1,
                platform=platform,
                status=status,
                summary={},
                started_at=when(started),
                finished_at=when(finished),
            )

        def game(igdb_id, card_minute):
            add("igdb_games", igdb_id=igdb_id, name=str(igdb_id), raw_data={}, fetched_at=when(0))
            add(
                "board_cards",
                profile_id=1,
                igdb_id=igdb_id,
                column_id=1,
                position=igdb_id,
                notes="",
                created_at=when(card_minute),
                updated_at=when(card_minute),
            )

        def item(igdb_id, seen_minute=12, profile_id=1, method="exact_title"):
            add(
                "gog_library_items",
                profile_id=profile_id,
                product_id=str(igdb_id),
                source_title="x",
                app_type="game",
                igdb_id=igdb_id,
                match_method=method,
                raw_data={},
                first_seen_at=when(seen_minute),
                last_seen_at=when(seen_minute),
                updated_at=when(seen_minute),
            )

        game(1, 15)
        item(1)
        game(2, 15)
        add("steam_wishlist_items", profile_id=1, app_id="2", igdb_id=2, first_seen_at=when(12), last_seen_at=when(12))
        game(3, 16)
        item(3, method="manual")
        game(4, 16)
        game(5, 16)
        item(5, profile_id=2)
        game(6, 17)
        item(6, 18)
        game(7, 21)
        item(7)
        game(8, 23)
        item(8)
        game(9, 30)
        item(9)
        game(10, 15)
        item(10)
    engine.dispose()
    alembic(url, "upgrade", "head")
    engine = create_engine(url)
    with engine.connect() as db:
        table = Table("board_cards", MetaData(), autoload_with=db)
        marked = db.scalars(select(table.c.igdb_id).where(table.c.added_by_sync)).all()
    engine.dispose()
    assert sorted(marked) == [1, 2]
