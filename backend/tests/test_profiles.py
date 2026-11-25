import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.board import ensure_card
from app.config import get_settings
from app.database import Base, get_db
from app.integrations import credentials_for
from app.models import (
    BoardCard,
    BoardColumn,
    IGDBGame,
    IntegrationCredential,
    Profile,
    SteamLibraryItem,
    SyncRun,
    utcnow,
)

BACKEND = Path(__file__).resolve().parents[1]
HEADER = "X-Gamestack-Profile"


@pytest.fixture
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def settings_env(monkeypatch):
    def apply(**values):
        for key, value in values.items():
            monkeypatch.setenv(key.upper(), value)
        get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def client(factory):
    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def new_profile(client, name):
    response = client.post("/api/v1/profiles", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"], {HEADER: str(response.json()["id"])}


def add_game(factory, igdb_id=1):
    with factory() as db:
        db.add(IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", raw_data={}))
        db.commit()


def test_fresh_install_has_no_profiles_and_the_picker_creates_them(client, factory):
    assert client.get("/api/v1/profiles").json() == {"profiles": []}
    assert client.get("/api/v1/board").status_code == 401  # nothing is chosen yet
    pid, headers = new_profile(client, "Sam")
    assert len(client.get("/api/v1/board", headers=headers).json()["columns"]) == 7
    assert client.get("/api/v1/profiles").json()["profiles"] == [{"id": pid, "name": "Sam"}]


def test_a_profile_must_be_chosen_and_must_exist(client):
    assert client.get("/api/v1/board").status_code == 401
    assert client.get("/api/v1/board", headers={HEADER: "abc"}).status_code == 401
    assert client.get("/api/v1/board", headers={HEADER: "999"}).status_code == 401
    # Probes and the picker work without a choice.
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/ready").status_code == 200
    assert client.get("/api/v1/profiles").status_code == 200


def test_profile_names_are_cleaned_and_unique_ignoring_case(client):
    new_profile(client, "  Sam   Smith ")
    assert client.get("/api/v1/profiles").json()["profiles"][0]["name"] == "Sam Smith"
    assert client.post("/api/v1/profiles", json={"name": "sam smith"}).status_code == 409
    assert client.post("/api/v1/profiles", json={"name": "   "}).status_code == 400
    assert client.post("/api/v1/profiles", json={"name": "x" * 41}).status_code == 422
    other_id, _ = new_profile(client, "Alex")
    assert client.patch(f"/api/v1/profiles/{other_id}", json={"name": "SAM SMITH"}).status_code == 409
    renamed = client.patch(f"/api/v1/profiles/{other_id}", json={"name": "Alexandra"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Alexandra"
    assert client.patch("/api/v1/profiles/999", json={"name": "Nobody"}).status_code == 404


def test_profiles_are_isolated_from_each_other(client, factory):
    add_game(factory)
    _, alice = new_profile(client, "Alice")
    _, bob = new_profile(client, "Bob")
    assert client.post("/api/v1/columns", json={"name": "Alice only"}, headers=alice).status_code == 201
    names = [c["name"] for c in client.get("/api/v1/board", headers=bob).json()["columns"]]
    assert "Alice only" not in names and len(names) == 7

    a_cols = client.get("/api/v1/board", headers=alice).json()["columns"]
    b_cols = client.get("/api/v1/board", headers=bob).json()["columns"]
    with factory() as db:
        card = ensure_card(db, int(alice[HEADER]), db.get(IGDBGame, 1), a_cols[0]["id"])
        db.commit()
        card_id = card.id
    # Bob cannot read, edit, move or delete Alice's rows: for him they do not exist.
    assert client.patch(f"/api/v1/cards/{card_id}", json={"notes": "x"}, headers=bob).status_code == 404
    move = {"target_column_id": b_cols[0]["id"]}
    assert client.patch(f"/api/v1/cards/{card_id}/move", json=move, headers=bob).status_code == 404
    assert client.patch(f"/api/v1/columns/{a_cols[0]['id']}", json={"name": "x"}, headers=bob).status_code == 404
    assert client.delete(f"/api/v1/columns/{a_cols[0]['id']}", headers=bob).status_code == 404
    # Alice cannot move her card into Bob's column or add a game to it.
    assert client.patch(f"/api/v1/cards/{card_id}/move", json=move, headers=alice).status_code == 404
    resp = client.post("/api/v1/games", json={"igdb_id": 1, "column_id": b_cols[0]["id"]}, headers=alice)
    assert resp.status_code == 400
    ids = [c["id"] for c in a_cols]
    assert client.put("/api/v1/columns/order", json={"column_ids": ids}, headers=bob).status_code == 400
    assert client.get("/api/v1/games/1", headers=alice).json()["card"]["id"] == card_id
    assert client.get("/api/v1/games/1", headers=bob).json()["card"] is None


def test_same_game_can_be_on_two_boards(client, factory):
    add_game(factory)
    a, _ = new_profile(client, "Alice")
    b, _ = new_profile(client, "Bob")
    with factory() as db:
        for pid in (a, b):
            assert ensure_card(db, pid, db.get(IGDBGame, 1)) is not None
        db.commit()
        assert len(db.scalars(select(BoardCard)).all()) == 2


def test_deleting_a_profile_removes_only_its_data(client, factory):
    add_game(factory)
    a, alice = new_profile(client, "Alice")
    b, bob = new_profile(client, "Bob")
    client.put("/api/v1/integrations/steam", json={"api_key": "k", "steam_id": "76561198000000000"}, headers=alice)
    with factory() as db:
        for pid in (a, b):
            ensure_card(db, pid, db.get(IGDBGame, 1))
            db.add(SteamLibraryItem(profile_id=pid, app_id="10", source_title="X", raw_data={}))
            db.add(SyncRun(profile_id=pid, platform="steam", status="completed", summary={}))
        db.commit()
    assert client.delete(f"/api/v1/profiles/{a}").status_code == 204
    with factory() as db:
        assert db.get(Profile, a) is None
        for model in (BoardCard, BoardColumn, SteamLibraryItem, SyncRun, IntegrationCredential):
            assert all(row.profile_id == b for row in db.scalars(select(model)).all()), model
        assert db.scalar(select(BoardCard).where(BoardCard.profile_id == b)) is not None
    assert client.get("/api/v1/board", headers=alice).status_code == 401  # the stale choice is rejected
    assert client.get("/api/v1/board", headers=bob).status_code == 200
    assert client.delete(f"/api/v1/profiles/{a}").status_code == 404


def test_profile_limit(client, monkeypatch):
    from app import profiles

    monkeypatch.setattr(profiles, "MAX_PROFILES", 2)
    new_profile(client, "One")
    new_profile(client, "Two")
    assert client.post("/api/v1/profiles", json={"name": "Three"}).status_code == 409


def test_clearing_notes_with_null_does_not_500(client, factory):
    add_game(factory)
    pid, headers = new_profile(client, "Sam")
    column = client.get("/api/v1/board", headers=headers).json()["columns"][0]["id"]
    with factory() as db:
        card_id = ensure_card(db, pid, db.get(IGDBGame, 1), column).id
        db.commit()
    assert client.patch(f"/api/v1/cards/{card_id}", json={"notes": "hi"}, headers=headers).status_code == 200
    cleared = client.patch(f"/api/v1/cards/{card_id}", json={"notes": None}, headers=headers)
    assert cleared.status_code == 200 and cleared.json()["notes"] == ""


def test_security_headers_present(client):
    response = client.get("/api/v1/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_steam_id_is_personal_but_the_api_key_can_be_shared(client, factory, settings_env):
    settings_env(steam_api_key="shared-key")
    _, alice = new_profile(client, "Alice")
    _, bob = new_profile(client, "Bob")
    assert client.get("/api/v1/integrations", headers=alice).json()["steam"] == {
        "configured": False,
        "steam_id_hint": None,
        "shared_key": True,
        "import_wishlist": True,
    }
    saved = client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=alice)
    assert saved.status_code == 200
    assert client.get("/api/v1/integrations", headers=alice).json()["steam"]["configured"] is True
    assert client.get("/api/v1/integrations", headers=bob).json()["steam"]["configured"] is False
    with factory() as db:
        assert credentials_for(db, int(bob[HEADER]), "steam") == {
            "api_key": "shared-key",
            "steam_id": "",
            "import_wishlist": True,
        }


def test_stale_sync_does_not_block_new_syncs_but_fresh_one_does(client, factory, settings_env, monkeypatch):
    settings_env(steam_api_key="shared-key")
    monkeypatch.setattr(main, "_run_sync_task", lambda run_id: None)
    pid, alice = new_profile(client, "Alice")
    _, bob = new_profile(client, "Bob")
    client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=alice)
    with factory() as db:
        stale = SyncRun(profile_id=pid, platform="steam", status="running", summary={})
        stale.started_at = utcnow() - timedelta(hours=2)
        db.add(stale)
        db.commit()
        stale_id = stale.id
    first = client.post("/api/v1/sync/steam", headers=alice)
    assert first.status_code == 202
    assert client.post("/api/v1/sync/steam", headers=alice).status_code == 409
    runs = {r["id"]: r for r in client.get("/api/v1/sync/runs", headers=alice).json()["runs"]}
    assert runs[stale_id]["status"] == "failed"
    assert client.get(f"/api/v1/sync/runs/{first.json()['id']}", headers=bob).status_code == 404
    assert client.get("/api/v1/sync/runs", headers=bob).json()["runs"] == []


def _legacy_db(tmp_path, with_data):
    db_file = tmp_path / "legacy.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def run(*args):
        subprocess.run([sys.executable, *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    run("-m", "alembic", "upgrade", "0003_user_rating_1_to_5")
    if with_data:
        with sqlite3.connect(db_file) as con:
            con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (5,'Old','{}','2026-01-01')")
            con.execute("INSERT INTO board_columns (id,name,position,created_at) VALUES (9,'Owned',1024,'2026-01-01')")
            con.execute(
                "INSERT INTO board_cards (igdb_id,column_id,position,notes,user_rating,created_at,updated_at)"
                " VALUES (5,9,1024,'keep me',4,'2026-01-01','2026-01-01')"
            )
            con.execute(
                "INSERT INTO steam_library_items (app_id,source_title,app_type,igdb_id,raw_data,first_seen_at,"
                "last_seen_at,updated_at) VALUES ('10','Old','game',5,'{}','2026-01-01','2026-01-01','2026-01-01')"
            )
            con.execute(
                "INSERT INTO integration_credentials (platform,encrypted_payload,updated_at)"
                " VALUES ('steam','x','2026-01-01')"
            )
    run("-m", "app.migrate")
    return db_file


def test_upgrade_gives_existing_data_to_one_profile_named_me(tmp_path):
    db_file = _legacy_db(tmp_path, with_data=True)
    with sqlite3.connect(db_file) as con:
        (me,) = con.execute("SELECT id FROM profiles WHERE name = 'Me'").fetchone()
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (1,)
        assert con.execute("SELECT profile_id, notes, user_rating FROM board_cards").fetchall() == [(me, "keep me", 4)]
        assert con.execute("SELECT profile_id FROM board_columns WHERE id=9").fetchone() == (me,)
        assert con.execute("SELECT profile_id, app_id FROM steam_library_items").fetchall() == [(me, "10")]
        assert con.execute("SELECT profile_id, platform FROM integration_credentials").fetchall() == [(me, "steam")]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        fks = {row[2] for row in con.execute("PRAGMA foreign_key_list(board_cards)")}
        assert fks == {"profiles", "igdb_games", "board_columns"}  # still points at the renamed table


def test_upgrade_of_an_empty_database_creates_no_profile(tmp_path):
    db_file = _legacy_db(tmp_path, with_data=False)
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (0,)


def test_completed_falls_back_to_owned_not_the_wishlist(factory):
    with factory() as db:
        profile = Profile(name="Renamer", name_key="renamer")
        db.add(profile)
        db.flush()
        db.add_all(
            [
                BoardColumn(profile_id=profile.id, name="Wishlist", position=1024),
                BoardColumn(profile_id=profile.id, name="Owned", position=2048),
                BoardColumn(profile_id=profile.id, name="Done", position=3072),
                IGDBGame(igdb_id=1, name="A", raw_data={}),
                IGDBGame(igdb_id=2, name="B", raw_data={}),
            ]
        )
        db.flush()
        assert ensure_card(db, profile.id, db.get(IGDBGame, 1), default_column="completed").column.name == "Owned"
        owned = db.scalar(select(BoardColumn).where(BoardColumn.name == "Owned"))
        db.delete(owned)
        db.flush()
        assert ensure_card(db, profile.id, db.get(IGDBGame, 2), default_column="completed").column.name == "Wishlist"


def test_ensure_card_survives_losing_a_race_with_another_insert(factory):
    with factory() as db:
        profile = Profile(name="Racer", name_key="racer")
        db.add(profile)
        db.flush()
        column = BoardColumn(profile_id=profile.id, name="Owned", position=1024)
        game = IGDBGame(igdb_id=1, name="A", raw_data={})
        db.add_all([column, game])
        db.flush()
        winner = BoardCard(profile_id=profile.id, igdb_id=1, column_id=column.id, position=1024, notes="mine")
        db.add(winner)
        db.commit()
        # The lookup misses the card, as it does when a concurrent sync inserts it right after the SELECT.
        real_scalar, misses = db.scalar, []

        def scalar(statement, *args, **kwargs):
            if not misses:
                misses.append(1)
                return None
            return real_scalar(statement, *args, **kwargs)

        db.scalar = scalar
        card = ensure_card(db, profile.id, game, default_column="owned")
        assert card.id == winner.id and card.notes == "mine"
        db.add(BoardColumn(profile_id=profile.id, name="Later", position=2048))
        db.commit()  # the session is still usable: the failed insert did not poison the transaction
        assert len(db.scalars(select(BoardCard)).all()) == 1
