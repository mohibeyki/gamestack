import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app import deals, igdb, upcoming
from app.models import BoardCard, BoardColumn, Profile, SteamPrice, SteamWishlistItem, utcnow
from tests.helpers import add_card, new_profile
from tests.test_mcp import ok

REFRESH = "/api/v1/internal/refresh-upcoming"
SECRET = {"Authorization": "Bearer cron"}


def item(app_id, final, original=None, pct=None, ends=None):
    option = {"final_price_in_cents": str(final), "formatted_final_price": f"${final / 100:.2f}"}
    if pct:
        option |= {
            "original_price_in_cents": str(original),
            "formatted_original_price": f"${original / 100:.2f}",
            "discount_pct": pct,
            "active_discounts": [{"discount_end_date": int(ends.timestamp())}] if ends else [],
        }
    return {"appid": app_id, "success": 1, "best_purchase_option": option}


class Store:
    def __init__(self, monkeypatch):
        self.items = {}
        self.asked = []
        self.answer = None
        monkeypatch.setattr(deals.httpx, "get", self.get)

    def get(self, url, params, timeout):
        ids = [entry["appid"] for entry in json.loads(params["input_json"])["ids"]]
        self.asked.append(ids)
        if self.answer is not None:
            return self.answer
        unknown = {"appid": 0, "success": 15}
        return httpx.Response(200, json={"response": {"store_items": [self.items.get(i, unknown) for i in ids]}})


@pytest.fixture
def store(monkeypatch, settings_env):
    settings_env(cron_secret="cron", igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(upcoming, "refresh_cache", lambda db: {"games": 0})
    monkeypatch.setattr(igdb, "store_ids_for_games", lambda db, ids, source: {})
    return Store(monkeypatch)


@pytest.fixture
def library(client, factory, store):
    profile_id, _ = new_profile(client)

    def wish(igdb_id, name, app_id=None, status="Wishlist", **fields):
        with factory() as db:
            column = db.scalar(
                select(BoardColumn).where(BoardColumn.profile_id == profile_id, BoardColumn.name == status)
            )
            add_card(db, db.get(Profile, profile_id), column, igdb_id, name, **fields)
            if app_id:
                db.add(SteamWishlistItem(profile_id=profile_id, app_id=str(app_id), igdb_id=igdb_id))
            db.commit()

    return wish


def run(client):
    response = client.post(REFRESH, headers=SECRET)
    assert response.status_code == 200, response.text
    return response.json()["prices"]


def on_sale(client):
    return [(card["game"]["name"], card["price"]) for card in client.get("/api/v1/on-sale").json()["cards"]]


def card_of(client, igdb_id):
    return client.get(f"/api/v1/games/{igdb_id}").json()["card"]


def row(factory, igdb_id):
    with factory() as db:
        return db.get(SteamPrice, igdb_id)


def age(factory, **fields):
    with factory() as db:
        for price in db.scalars(select(SteamPrice)):
            for name, value in fields.items():
                setattr(price, name, value)
        db.commit()


def test_on_sale_is_sorted_by_discount_and_follows_the_target(client, library, store):
    later = utcnow() + timedelta(days=3)
    library(1, "Small", app_id=11)
    library(2, "Big", app_id=12)
    library(3, "Over target", app_id=13, target_price_cents=300)
    library(4, "Cheap enough", app_id=14, target_price_cents=1000)
    library(5, "Full price", app_id=15)
    library(6, "Hidden", app_id=16, hidden=True)
    library(7, "Owned", app_id=17, status="Owned")
    store.items = {
        11: item(11, 900, 1000, 10, later),
        12: item(12, 250, 1000, 75, later),
        13: item(13, 500, 1000, 50, later),
        14: item(14, 1000),
        15: item(15, 1000),
        16: item(16, 100, 1000, 90, later),
        17: item(17, 100, 1000, 90, later),
    }
    assert run(client) == {"games": 5, "updated": 5, "failed_batches": 0}
    found = on_sale(client)
    assert [name for name, _ in found] == ["Cheap enough", "Big", "Small"]
    found = found[1:]
    assert found[0][1]["final"] == "$2.50"
    assert found[0][1]["original"] == "$10.00"
    assert found[0][1]["url"] == "https://store.steampowered.com/app/12/"
    assert card_of(client, 3)["price"]["on_sale"] is False
    board = client.get("/api/v1/board").json()
    priced = {c["game"]["name"] for col in board["columns"] for c in col["cards"] if c["price"]}
    assert priced == {"Small", "Big", "Over target", "Cheap enough", "Full price"}
    assert [g["name"] for g in ok("list_games", {"on_sale": True})["games"]] == ["Big", "Cheap enough", "Small"]
    assert card_of(client, 1)["price"]["on_sale"] is True


def test_an_ended_discount_is_not_shown_before_the_next_check(client, factory, library, store):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 250, 1000, 75, utcnow() + timedelta(days=1))}
    run(client)
    age(factory, discount_ends_at=utcnow() - timedelta(minutes=1))
    assert on_sale(client) == []
    price = card_of(client, 1)["price"]
    assert (price["final"], price["original"], price["discount_pct"], price["ends_at"]) == ("$10.00", None, 0, None)


def test_lowest_price_seen_needs_thirty_days(client, factory, library, store):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500, 1000, 50)}
    run(client)
    assert card_of(client, 1)["price"]["lowest_seen"] is False
    age(factory, tracked_since=utcnow() - timedelta(days=31))
    assert card_of(client, 1)["price"]["lowest_seen"] is True
    store.items = {11: item(11, 900, 1000, 10)}
    run(client)
    assert card_of(client, 1)["price"]["lowest_seen"] is False
    assert row(factory, 1).lowest_cents == 500


def test_a_price_without_a_discount_is_never_the_lowest_seen(client, factory, library, store):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500)}
    run(client)
    age(factory, tracked_since=utcnow() - timedelta(days=31))
    assert card_of(client, 1)["price"]["lowest_seen"] is False


def test_a_price_that_steam_stops_confirming_expires(client, factory, library, store):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 250, 1000, 75)}
    run(client)
    age(factory, checked_at=utcnow() - timedelta(days=3))
    store.items = {}
    run(client)
    assert card_of(client, 1)["price"] is None
    assert on_sale(client) == []
    assert row(factory, 1).lowest_cents == 250


@pytest.mark.parametrize("flag", ["price_cannot_be_displayed_as_discount", "hide_discount_pct_for_compliance"])
def test_a_discount_that_steam_says_to_hide_is_not_shown(client, library, store, flag):
    library(1, "Alpha", app_id=11)
    hidden = item(11, 250, 1000, 75, utcnow() + timedelta(days=1))
    hidden["best_purchase_option"][flag] = True
    store.items = {11: hidden}
    run(client)
    price = card_of(client, 1)["price"]
    assert (price["final"], price["original"], price["discount_pct"], price["ends_at"]) == ("$2.50", None, 0, None)


def test_another_country_replaces_the_price_and_the_lowest(client, factory, library, store, settings_env):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500)}
    run(client)
    settings_env(store_country="de")
    assert card_of(client, 1)["price"] is None
    store.items = {11: item(11, 900)}
    run(client)
    assert (row(factory, 1).country, row(factory, 1).lowest_cents) == ("DE", 900)


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"response": {"store_items": [{"appid": 11, "success": 1}]}}),
        httpx.Response(200, json={"response": {"store_items": [None, {"appid": 0, "success": 15}]}}),
    ],
    ids=["error", "not-json", "wrong-shape", "no-price", "unknown-app"],
)
def test_a_bad_answer_keeps_the_stored_price(client, factory, library, store, answer):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500)}
    run(client)
    store.answer = answer
    run(client)
    assert card_of(client, 1)["price"]["final"] == "$5.00"


def test_a_failed_batch_does_not_stop_the_others(client, factory, library, store, monkeypatch):
    monkeypatch.setattr(deals, "BATCH_SIZE", 1)
    library(1, "Alpha", app_id=11)
    library(2, "Beta", app_id=12)
    calls = []
    real = store.get

    def flaky(url, params, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("down")
        return real(url, params, timeout)

    monkeypatch.setattr(deals.httpx, "get", flaky)
    store.items = {11: item(11, 100), 12: item(12, 200)}
    assert run(client) == {"games": 2, "updated": 1, "failed_batches": 1}


def test_the_price_check_stops_at_its_deadline(client, library, store, monkeypatch):
    from app import main

    library(1, "Alpha", app_id=11)
    monkeypatch.setattr(main, "REFRESH_DEADLINE_SECONDS", -1)
    assert run(client)["updated"] == 0
    assert store.asked == []


def listing(monkeypatch, ids_by_game):
    monkeypatch.setattr(
        igdb, "store_ids_for_games", lambda db, ids, source: {i: ids_by_game[i] for i in ids if i in ids_by_game}
    )


@pytest.mark.parametrize("first", [{"type": 1}, {"type": 4}, {"best_purchase_option": None}], ids=str)
def test_the_first_app_id_with_a_price_for_a_game_is_kept(client, factory, library, store, monkeypatch, first):
    listing(monkeypatch, {1: {"1100", "900"}})
    library(1, "Alpha")
    store.items = {900: item(900, 100) | first, 1100: item(1100, 500) | {"type": 0}}
    assert run(client)["updated"] == 1
    assert row(factory, 1).app_id == "1100"
    assert card_of(client, 1)["price"]["final"] == "$5.00"


def test_an_app_id_that_loses_its_price_gives_way_to_another(client, factory, library, store, monkeypatch):
    listing(monkeypatch, {1: {"1100", "900"}})
    library(1, "Alpha")
    store.items = {900: item(900, 100)}
    run(client)
    store.items = {1100: item(1100, 500)}
    run(client)
    assert (row(factory, 1).app_id, row(factory, 1).final_cents, row(factory, 1).lowest_cents) == ("1100", 500, 500)


def test_the_igdb_id_wins_over_a_users_match(client, factory, library, store, monkeypatch):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 99), 900: item(900, 5999)}
    run(client)
    assert row(factory, 1).app_id == "11"
    listing(monkeypatch, {1: {"900"}})
    run(client)
    assert (row(factory, 1).app_id, row(factory, 1).lowest_cents) == ("900", 5999)


def test_the_price_of_a_removed_match_is_forgotten(client, factory, library, store):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 99)}
    run(client)
    with factory() as db:
        db.delete(db.scalar(select(SteamWishlistItem)))
        db.commit()
    run(client)
    assert card_of(client, 1)["price"] is None
    assert row(factory, 1).app_id is None


def test_known_games_are_priced_first_and_one_igdb_error_ends_the_lookup(client, library, store, monkeypatch):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500)}
    run(client)
    library(2, "Beta")
    library(3, "Gamma")
    asked_before_lookup = []

    def down(db, ids, source):
        asked_before_lookup.append(list(store.asked))
        raise igdb.IGDBError("down")

    monkeypatch.setattr(igdb, "EXTERNAL_BATCH_SIZE", 1)
    monkeypatch.setattr(igdb, "store_ids_for_games", down)
    store.asked.clear()
    assert run(client)["updated"] == 1
    assert asked_before_lookup == [[[11]]]


def test_another_upcoming_error_does_not_stop_the_price_check(client, factory, library, store, monkeypatch):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500)}

    def broken(db):
        raise TypeError("bad record")

    monkeypatch.setattr(upcoming, "refresh_cache", broken)
    with pytest.raises(TypeError):
        client.post(REFRESH, headers=SECRET)
    assert row(factory, 1).final_cents == 500


def test_neither_half_of_the_refresh_stops_the_other(client, factory, library, store, monkeypatch):
    library(1, "Alpha", app_id=11)
    store.items = {11: item(11, 500)}

    def broken(*_):
        raise igdb.IGDBError("IGDB is down")

    monkeypatch.setattr(upcoming, "refresh_cache", broken)
    assert client.post(REFRESH, headers=SECRET).status_code == 502
    assert row(factory, 1).final_cents == 500
    monkeypatch.setattr(upcoming, "refresh_cache", lambda db: {"games": 7})
    monkeypatch.setattr(deals, "refresh", broken)
    assert client.post(REFRESH, headers=SECRET).json()["games"] == 7


def test_the_target_price_is_something_of_the_users(client, factory, library, store):
    library(1, "Alpha")
    card_id = card_of(client, 1)["id"]
    url = f"/api/v1/cards/{card_id}"
    assert client.patch(url, json={"target_price_cents": 0}).status_code == 422
    assert client.patch(url, json={"target_price_cents": 999}).json()["target_price_cents"] == 999
    assert client.get("/api/v1/export.json").json()["games"][0]["target_price_cents"] == 999
    assert client.delete(url).status_code == 204
    assert client.post("/api/v1/games", json={"igdb_id": 1, "restore": True}).status_code == 201
    assert card_of(client, 1)["target_price_cents"] == 999
    with factory() as db:
        assert db.scalar(select(BoardCard.target_price_cents)) == 999
    assert (
        client.patch(f"/api/v1/cards/{card_of(client, 1)['id']}", json={"target_price_cents": None}).status_code == 200
    )
    assert card_of(client, 1)["target_price_cents"] is None
