"""Linking unmatched titles by IGDB id or link, and changing the IGDB game of a library entry."""

import pytest
from sqlalchemy import select

from app import igdb as igdb_module
from app import main
from app.models import BoardCard, DismissedGame, GOGLibraryItem, IGDBGame
from tests.fakes import gog_connect, gog_fake_igdb, gog_run_sync, product
from tests.helpers import new_profile


@pytest.fixture
def fake(fake_gog):
    return fake_gog


@pytest.fixture
def unknown_slugs(monkeypatch):
    known = {"hades": 300}

    def request(db, query, endpoint="games"):
        slug = query.split('slug = "')[1].split('"')[0]
        return [{"id": known[slug]}] if slug in known else []

    monkeypatch.setattr(igdb_module, "_request", request)


def synced_library(client, factory, fake, monkeypatch, titles=("Alpha",), games=None):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(10 + i, title) for i, title in enumerate(titles)]
    gog_fake_igdb(monkeypatch, games or {})
    gog_run_sync(client, factory, h)
    return pid, h


def match(client, key, **body):
    return client.post(f"/api/v1/sync/gog/items/{key}/match", json=body)


def item(factory, key):
    with factory() as db:
        return db.scalar(select(GOGLibraryItem).where(GOGLibraryItem.product_id == key))


def card(factory, igdb_id):
    with factory() as db:
        return db.scalar(select(BoardCard).where(BoardCard.igdb_id == igdb_id))


def test_an_unmatched_title_links_by_igdb_id_text_or_number(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch, ("Alpha", "Beta"))
    assert match(client, 10, igdb_ref=" 77 ").json()["game"]["igdb_id"] == 77
    assert match(client, 11, igdb_id=78).status_code == 200
    assert (item(factory, "10").igdb_id, item(factory, "10").match_method) == (77, "manual")
    assert card(factory, 78) is not None


def test_an_unmatched_title_links_by_igdb_game_url(client, factory, fake, monkeypatch, unknown_slugs):
    synced_library(client, factory, fake, monkeypatch)
    response = match(client, 10, igdb_ref="https://www.igdb.com/games/hades?x=1")
    assert response.status_code == 200 and response.json()["game"]["igdb_id"] == 300
    assert item(factory, "10").igdb_id == 300


def test_unknown_ids_slugs_and_text_give_clear_errors(client, factory, fake, monkeypatch, unknown_slugs):
    synced_library(client, factory, fake, monkeypatch)
    monkeypatch.setattr(igdb_module, "get_games_by_ids", lambda db, ids: [])
    assert "No IGDB game" in match(client, 10, igdb_ref="999").json()["detail"]
    assert match(client, 10, igdb_ref="https://igdb.com/games/nope").status_code == 404
    assert match(client, 10, igdb_ref="not a game").status_code == 422
    assert match(client, 10).status_code == 422
    assert match(client, 10, igdb_id=1, igdb_ref="2").status_code == 422
    assert item(factory, "10").igdb_id is None


def test_igdb_not_configured_is_reported(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch)
    monkeypatch.undo()
    response = match(client, 10, igdb_ref="https://www.igdb.com/games/hades")
    assert response.status_code == 502 and "not configured" in response.json()["detail"]


def test_changing_a_match_moves_the_card_with_its_fields(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    with factory() as db:
        old = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 1))
        old_id, column_id = old.id, old.column_id
    client.patch(f"/api/v1/cards/{old_id}", json={"notes": "mine", "user_rating": 4, "finish_date": "2026-01-02"})
    response = client.post("/api/v1/games/1/match", json={"igdb_ref": "55"})
    assert response.status_code == 200 and response.json()["card_id"] == old_id
    moved = card(factory, 55)
    assert (moved.id, moved.column_id, moved.notes, moved.user_rating) == (old_id, column_id, "mine", 4)
    assert str(moved.finish_date) == "2026-01-02" and card(factory, 1) is None
    assert (item(factory, "10").igdb_id, item(factory, "10").match_method) == (55, "manual")
    assert [s["platform"] for s in client.get("/api/v1/games/55").json()["stores"]] == ["GOG"]


def test_changing_a_match_onto_a_game_with_a_card_keeps_that_card_and_fills_its_gaps(
    client, factory, fake, monkeypatch
):
    synced_library(client, factory, fake, monkeypatch, ("Alpha", "Beta"), {"Alpha": 1, "Beta": 2})
    old, kept = card(factory, 1).id, card(factory, 2).id
    client.patch(f"/api/v1/cards/{old}", json={"notes": "old notes", "user_rating": 5})
    client.patch(f"/api/v1/cards/{kept}", json={"user_rating": 2})
    assert client.post("/api/v1/games/1/match", json={"igdb_id": 2}).json()["card_id"] == kept
    merged = card(factory, 2)
    assert (merged.id, merged.user_rating, merged.notes) == (kept, 2, "old notes")
    assert card(factory, 1) is None
    assert {item(factory, "10").igdb_id, item(factory, "11").igdb_id} == {2}


def test_changing_the_game_of_a_card_without_store_items_swaps_the_game(client, factory, monkeypatch):
    pid, _ = new_profile(client)
    monkeypatch.setattr(main, "add_game_by_id", _game)
    created = client.post("/api/v1/games", json={"igdb_id": 5}).json()
    client.patch(f"/api/v1/cards/{created['card_id']}", json={"notes": "n"})
    with factory() as db:
        _game(db, 6)
        db.add(DismissedGame(profile_id=pid, igdb_id=6))
        db.commit()
    response = client.post("/api/v1/games/5/match", json={"igdb_id": 6})
    assert response.json()["card_id"] == created["card_id"]
    assert card(factory, 6).notes == "n" and card(factory, 5) is None
    with factory() as db:
        assert db.scalars(select(DismissedGame)).all() == []


def _game(db, igdb_id):
    game = db.get(IGDBGame, igdb_id)
    if game is None:
        game = IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={"game_type": 0})
        db.add(game)
        db.flush()
    return game


def test_changing_a_match_rejects_unknown_games_and_dlc(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    assert client.post("/api/v1/games/999/match", json={"igdb_id": 5}).status_code == 404
    monkeypatch.setattr(
        main, "add_game_by_id", lambda db, i: IGDBGame(igdb_id=i, name="DLC", raw_data={"game_type": 1})
    )
    assert client.post("/api/v1/games/1/match", json={"igdb_id": 9}).status_code == 400
    assert card(factory, 1) is not None


def test_a_later_sync_keeps_the_manual_match(client, factory, fake, monkeypatch):
    pid, h = synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    client.post("/api/v1/games/1/match", json={"igdb_id": 55})
    status, summary, _ = gog_run_sync(client, factory, h)
    assert status == "completed" and summary["already_matched"] == 1
    assert (item(factory, "10").igdb_id, item(factory, "10").match_method) == (55, "manual")
    assert card(factory, 55) is not None and card(factory, 1) is None
