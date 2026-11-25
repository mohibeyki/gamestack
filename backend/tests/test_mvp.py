import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import igdb as igdb_module
from app import steam
from app.database import Base, get_db
from app.database import engine as app_engine
from app.main import app
from app.models import BoardCard, BoardColumn, IGDBGame, Profile, SteamLibraryItem, SyncRun
from app.security import decrypt_secret, encrypt_secret


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def client(session_factory):
    def override_db():
        with session_factory() as db:
            yield db

    Base.metadata.create_all(app_engine)
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def seed_board(factory, client):
    with factory() as db:
        user = Profile(name="Me", name_key="me")
        db.add(user)
        db.flush()
        client.headers["X-Gamestack-Profile"] = str(user.id)
        wishlist = BoardColumn(profile_id=user.id, name="Wishlist", position=1024)
        owned = BoardColumn(profile_id=user.id, name="Owned", position=2048)
        completed = BoardColumn(profile_id=user.id, name="Completed", position=3072)
        db.add_all([wishlist, owned, completed])
        db.flush()
        first = IGDBGame(igdb_id=101, name="Alpha", slug="alpha", raw_data={})
        second = IGDBGame(igdb_id=102, name="Beta", slug="beta", raw_data={})
        third = IGDBGame(igdb_id=103, name="Gamma", slug="gamma", raw_data={})
        db.add_all([first, second, third])
        db.flush()
        db.add_all(
            [
                BoardCard(profile_id=user.id, igdb_id=101, column_id=wishlist.id, position=1024),
                BoardCard(profile_id=user.id, igdb_id=102, column_id=wishlist.id, position=2048),
                BoardCard(profile_id=user.id, igdb_id=103, column_id=owned.id, position=1024),
            ]
        )
        db.commit()
        return wishlist.id, owned.id, completed.id


def test_board_returns_ordered_columns_and_compact_cards(client, session_factory):
    wishlist_id, _, _ = seed_board(session_factory, client)
    response = client.get("/api/v1/board")
    assert response.status_code == 200
    board = response.json()
    assert [column["name"] for column in board["columns"]] == ["Wishlist", "Owned", "Completed"]
    wishlist = next(column for column in board["columns"] if column["id"] == wishlist_id)
    assert [card["game"]["name"] for card in wishlist["cards"]] == ["Alpha", "Beta"]


def test_card_move_persists_order_and_column(client, session_factory):
    wishlist_id, owned_id, _ = seed_board(session_factory, client)
    with session_factory() as db:
        alpha = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101))
        gamma = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 103))
        alpha_id, gamma_id = alpha.id, gamma.id
    response = client.patch(
        f"/api/v1/cards/{alpha_id}/move", json={"target_column_id": owned_id, "before_card_id": gamma_id}
    )
    assert response.status_code == 200
    board = client.get("/api/v1/board").json()
    owned = next(column for column in board["columns"] if column["id"] == owned_id)
    assert [card["game"]["name"] for card in owned["cards"]] == ["Alpha", "Gamma"]
    wishlist = next(column for column in board["columns"] if column["id"] == wishlist_id)
    assert [card["game"]["name"] for card in wishlist["cards"]] == ["Beta"]


def test_custom_column_order_and_card_fields(client, session_factory):
    wishlist_id, owned_id, completed_id = seed_board(session_factory, client)
    response = client.put("/api/v1/columns/order", json={"column_ids": [completed_id, wishlist_id, owned_id]})
    assert response.status_code == 200
    board = client.get("/api/v1/board").json()
    assert [column["id"] for column in board["columns"]] == [completed_id, wishlist_id, owned_id]
    with session_factory() as db:
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101))
        card_id = card.id
    updated = client.patch(
        f"/api/v1/cards/{card_id}", json={"notes": "Great game", "user_rating": 4, "finish_date": "2026-09-27"}
    )
    assert updated.status_code == 200
    assert updated.json()["user_rating"] == 4
    assert updated.json()["finish_date"] == "2026-09-27"
    invalid_rating = client.patch(f"/api/v1/cards/{card_id}", json={"user_rating": 6})
    assert invalid_rating.status_code == 422
    fractional_rating = client.patch(f"/api/v1/cards/{card_id}", json={"user_rating": 4.5})
    assert fractional_rating.status_code == 422


def test_dlc_is_returned_nested_under_parent_card(client, session_factory):
    _, owned_id, _ = seed_board(session_factory, client)
    with session_factory() as db:
        parent = IGDBGame(igdb_id=300, name="Parent game", raw_data={})
        dlc = IGDBGame(igdb_id=301, name="Expansion", raw_data={"game_type": 1})
        db.add_all([parent, dlc])
        db.flush()
        db.add(BoardCard(profile_id=db.scalar(select(Profile.id)), igdb_id=300, column_id=owned_id, position=2048))
        from app.models import GameRelationship

        db.add(GameRelationship(parent_igdb_id=300, child_igdb_id=301, kind="dlc"))
        db.commit()
    response = client.get("/api/v1/board")
    assert response.status_code == 200
    board = response.json()
    all_cards = [card for column in board["columns"] for card in column["cards"]]
    parent_card = next(card for card in all_cards if card["igdb_id"] == 300)
    assert [item["name"] for item in parent_card["dlc"]] == ["Expansion"]
    assert 301 not in [card["igdb_id"] for card in all_cards]


def test_credentials_are_encrypted_and_round_trip():
    value = "a private integration secret"
    encrypted = encrypt_secret(value)
    assert encrypted != value
    assert value not in encrypted
    assert decrypt_secret(encrypted) == value


def test_successful_sync_removes_missing_source_rows_but_keeps_igdb_cards(session_factory, monkeypatch):
    with session_factory() as db:
        user = Profile(name="Me", name_key="me")
        db.add(user)
        db.flush()
        uid = user.id
        owned = BoardColumn(profile_id=uid, name="Owned", position=1024)
        db.add(owned)
        db.flush()
        old_game = IGDBGame(igdb_id=700, name="Retained IGDB game", raw_data={"game_type": 0})
        db.add(old_game)
        db.flush()
        db.add(BoardCard(profile_id=uid, igdb_id=700, column_id=owned.id, position=1024))
        db.add_all(
            [
                SteamLibraryItem(
                    profile_id=uid, app_id="old-matched", source_title="Retained IGDB game", igdb_id=700, raw_data={}
                ),
                SteamLibraryItem(
                    profile_id=uid,
                    app_id="old-unmatched",
                    source_title="Unmatched and removed",
                    igdb_id=None,
                    raw_data={},
                ),
            ]
        )
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        run_id = run.id

        monkeypatch.setattr(steam, "credentials_for", lambda *_: {"api_key": "x", "steam_id": "1"})
        monkeypatch.setattr(
            steam,
            "_fetch_owned",
            lambda *_: (
                [
                    {"appid": "new-app", "name": "New Game", "playtime_forever": 12},
                    {"appid": "same-game-other-source", "name": "New Game", "playtime_forever": 0},
                ],
                2,
            ),
        )
        monkeypatch.setattr(
            igdb_module, "external_game_map", lambda *_: {"new-app": 701, "same-game-other-source": 701}
        )
        monkeypatch.setattr(
            igdb_module, "get_games_by_ids", lambda *_: [{"id": 701, "name": "New Game", "game_type": 0}]
        )
        steam.run_sync(db, run_id)

        assert db.get(SyncRun, run_id).status == "completed"
        assert db.get(SteamLibraryItem, (uid, "old-matched")) is None
        assert db.get(SteamLibraryItem, (uid, "old-unmatched")) is None
        assert db.get(IGDBGame, 700) is not None
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 700)) is not None
        new_item = db.get(SteamLibraryItem, (uid, "new-app"))
        other_source = db.get(SteamLibraryItem, (uid, "same-game-other-source"))
        assert new_item and new_item.igdb_id == 701 and new_item.match_method == "steam_app_id"
        assert other_source and other_source.igdb_id == 701 and other_source.match_method == "steam_app_id"
        assert len(list(db.scalars(select(BoardCard).where(BoardCard.igdb_id == 701)).all())) == 1


def test_failed_sync_does_not_remove_existing_rows(session_factory, monkeypatch):
    with session_factory() as db:
        user = Profile(name="Me", name_key="me")
        db.add(user)
        db.flush()
        uid = user.id
        item = SteamLibraryItem(profile_id=uid, app_id="keep-me", source_title="Keep me", raw_data={})
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add_all([item, run])
        db.commit()
        run_id = run.id
        monkeypatch.setattr(steam, "credentials_for", lambda *_: {"api_key": "x", "steam_id": "1"})

        def fail_fetch(_):
            raise steam.SteamError("simulated incomplete response")

        monkeypatch.setattr(steam, "_fetch_owned", fail_fetch)
        steam.run_sync(db, run_id)
        assert db.get(SyncRun, run_id).status == "failed"
        assert db.get(SteamLibraryItem, (uid, "keep-me")) is not None


def test_igdb_failing_the_app_id_lookup_is_counted_and_does_not_fail_the_sync(session_factory, monkeypatch):
    with session_factory() as db:
        user = Profile(name="Me", name_key="me")
        db.add(user)
        db.flush()
        uid = user.id
        run = SyncRun(profile_id=uid, platform="steam", status="queued", summary={})
        db.add(run)
        db.commit()
        run_id = run.id
        monkeypatch.setattr(steam, "credentials_for", lambda *_: {"api_key": "x", "steam_id": "1"})
        monkeypatch.setattr(steam, "_fetch_owned", lambda *_: ([{"appid": "5", "name": "Five"}], 1))

        def down(*_):
            raise steam.IGDBError("IGDB is down")

        monkeypatch.setattr(igdb_module, "external_game_map", down)
        monkeypatch.setattr(steam, "match_exact_title", down)
        steam.run_sync(db, run_id)
        run = db.get(SyncRun, run_id)
        assert run.status == "completed"
        assert run.summary["igdb_lookup_errors"] == 2 and run.summary["unmatched"] == 1
        assert db.get(SteamLibraryItem, (uid, "5")).igdb_id is None
