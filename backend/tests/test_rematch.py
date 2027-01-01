from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app import igdb as igdb_module
from app import library, matching, rematch
from app.models import BoardCard, BoardColumn, DismissedGame, GOGLibraryItem, IGDBGame, Profile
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
    monkeypatch.setattr(library, "add_game_by_id", _game)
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
        assert [d.igdb_id for d in db.scalars(select(DismissedGame))] == [5]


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
        library, "add_game_by_id", lambda db, i: IGDBGame(igdb_id=i, name="DLC", raw_data={"game_type": 1})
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


def columns_of(factory):
    with factory() as db:
        return {c.name: c.id for c in db.scalars(select(BoardColumn))}


def put_card(client, card_id, **fields):
    assert client.patch(f"/api/v1/cards/{card_id}", json=fields).status_code == 200


def test_a_merge_keeps_the_old_place_while_the_kept_card_is_in_wishlist_and_joins_notes(
    client, factory, fake, monkeypatch
):
    synced_library(client, factory, fake, monkeypatch, ("Alpha", "Beta"), {"Alpha": 1, "Beta": 2})
    ids = columns_of(factory)
    old, kept = card(factory, 1), card(factory, 2)
    old_id, kept_id = old.id, kept.id
    client.patch(f"/api/v1/cards/{old_id}/move", json={"target_column_id": ids["Playing"], "position": 0})
    client.patch(f"/api/v1/cards/{kept_id}/move", json={"target_column_id": ids["Wishlist"], "position": 0})
    put_card(client, old_id, notes="old")
    put_card(client, kept_id, notes="kept")
    with factory() as db:
        db.get(BoardCard, kept_id).hidden = True
        db.commit()
    client.post("/api/v1/games/1/match", json={"igdb_id": 2})
    merged = card(factory, 2)
    assert (merged.id, merged.column_id, merged.notes, merged.hidden) == (kept_id, ids["Playing"], "old\n\nkept", False)


def test_a_merge_keeps_the_place_of_a_kept_card_that_is_past_wishlist(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch, ("Alpha", "Beta"), {"Alpha": 1, "Beta": 2})
    ids = columns_of(factory)
    client.patch(f"/api/v1/cards/{card(factory, 2).id}/move", json={"target_column_id": ids["Finished"], "position": 0})
    client.post("/api/v1/games/1/match", json={"igdb_id": 2})
    assert card(factory, 2).column_id == ids["Finished"]


def test_the_old_game_is_recorded_as_removed_so_a_sync_cannot_bring_it_back(client, factory, fake, monkeypatch):
    pid, h = synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    client.post("/api/v1/games/1/match", json={"igdb_id": 55})
    with factory() as db:
        assert db.get(DismissedGame, (pid, 1)) is not None
    client.post("/api/v1/games", json={"igdb_id": 1})
    with factory() as db:
        assert db.get(DismissedGame, (pid, 1)) is None


def test_matching_store_items_onto_a_removed_game_restores_its_fields(client, factory, fake, monkeypatch):
    pid, h = synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    with factory() as db:
        old = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 1))
        db.delete(old)
        db.flush()
        _game(db, 6)
        db.add(DismissedGame(profile_id=pid, igdb_id=6, notes="before", user_rating=3))
        db.commit()
    client.post("/api/v1/games/1/match", json={"igdb_id": 6})
    restored = card(factory, 6)
    assert (restored.notes, restored.user_rating) == ("before", 3)


def test_a_removed_game_with_store_items_stays_removed_under_the_new_game(client, factory, fake, monkeypatch):
    pid, h = synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    with factory() as db:
        db.delete(db.scalar(select(BoardCard).where(BoardCard.igdb_id == 1)))
        db.add(DismissedGame(profile_id=pid, igdb_id=1, notes="gone"))
        db.commit()
    client.post("/api/v1/games/1/match", json={"igdb_id": 55})
    assert card(factory, 55) is None and item(factory, "10").igdb_id == 55
    with factory() as db:
        assert db.get(DismissedGame, (pid, 55)).notes == "gone"


def test_a_dismissal_of_the_new_game_fills_the_moved_card(client, factory, fake, monkeypatch):
    pid, h = synced_library(client, factory, fake, monkeypatch, games={"Alpha": 1})
    with factory() as db:
        _game(db, 6)
        db.add(DismissedGame(profile_id=pid, igdb_id=6, notes="n", user_rating=2))
        db.commit()
    client.post("/api/v1/games/1/match", json={"igdb_id": 6})
    moved = card(factory, 6)
    assert (moved.notes, moved.user_rating) == ("n", 2)
    with factory() as db:
        assert db.get(DismissedGame, (pid, 6)) is None


def test_losing_the_race_for_the_new_card_merges_instead_of_failing(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch, ("Alpha", "Beta"), {"Alpha": 1, "Beta": 2})
    real = rematch._card_of
    calls = []

    def stale(db, profile_id, igdb_id):
        calls.append(igdb_id)
        return None if igdb_id == 2 and calls.count(2) == 1 else real(db, profile_id, igdb_id)

    monkeypatch.setattr(rematch, "_card_of", stale)
    assert client.post("/api/v1/games/1/match", json={"igdb_id": 2}).status_code == 200
    assert card(factory, 1) is None and card(factory, 2) is not None


@pytest.mark.parametrize(
    "text,expected",
    [
        ("https://www.igdb.com/games/hades/reviews", "hades"),
        ("https://m.igdb.com/games/hades?x=1#top", "hades"),
        ("igdb.com/games/Hades/", "hades"),
        ("42", 42),
    ],
)
def test_igdb_links_with_extra_parts_are_understood(text, expected):
    assert igdb_module.parse_igdb_ref(text) == expected


def test_a_link_name_is_looked_up_at_igdb_first_and_the_stored_row_is_the_fallback(factory, monkeypatch):
    with factory() as db:
        _game(db, 400).slug = "stale"
        db.commit()
        monkeypatch.setattr(igdb_module, "_request", lambda *a, **k: [{"id": 401}])
        monkeypatch.setattr(igdb_module, "add_game_by_id", lambda db, i: db.get(IGDBGame, i) or _game(db, i))
        assert igdb_module.add_game_by_slug(db, "stale").igdb_id == 401

        def down(*a, **k):
            raise igdb_module.IGDBError("down")

        monkeypatch.setattr(igdb_module, "_request", down)
        assert igdb_module.add_game_by_slug(db, "stale").igdb_id == 400


def test_merging_a_match_keeps_the_up_next_pin(client, factory, fake, monkeypatch):
    synced_library(client, factory, fake, monkeypatch, ("Alpha", "Beta"), {"Alpha": 1, "Beta": 2})
    old, kept = card(factory, 1).id, card(factory, 2).id
    client.put("/api/v1/up-next", json={"card_ids": [old]})
    client.post("/api/v1/games/1/match", json={"igdb_id": 2})
    assert [c["id"] for c in client.get("/api/v1/up-next").json()["cards"]] == [kept]


@pytest.mark.parametrize("change", [{"app_type": "other"}, {"igdb_id": 2}])
def test_a_sync_keeps_a_choice_made_after_it_loaded_the_title(session_factory, change):
    with session_factory() as db:
        profile = Profile()
        db.add(profile)
        db.flush()
        profile_id = profile.id
        db.add_all([IGDBGame(igdb_id=1, name="One"), IGDBGame(igdb_id=2, name="Two")])
        db.add(GOGLibraryItem(profile_id=profile_id, product_id="7", source_title="One"))
        db.commit()
    with session_factory() as db:
        row = db.get(GOGLibraryItem, (profile_id, "7"))
        with session_factory() as other:
            for name, value in change.items():
                setattr(other.get(GOGLibraryItem, (profile_id, "7")), name, value)
            other.commit()
        ctx = SimpleNamespace(db=db, profile_id=profile_id)
        assert matching.link_match(ctx, row, db.get(IGDBGame, 1), "exact_title", "owned") is False
        assert row.igdb_id != 1
        assert db.scalar(select(func.count()).select_from(BoardCard)) == 0


def test_titles_without_latin_letters_stay_different():
    assert matching.normalized_title("三国志") != matching.normalized_title("信長の野望")
    assert matching.normalized_title("Hades™ II") == matching.normalized_title("hades ii")
