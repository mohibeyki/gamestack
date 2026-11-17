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
from app.models import BoardCard, IGDBGame, SyncRun, User, utcnow

BACKEND = Path(__file__).resolve().parents[1]
ALICE = {"X-Forwarded-User": "alice@example.com"}
BOB = {"X-Forwarded-User": "bob@example.com"}


@pytest.fixture
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def settings_env(monkeypatch):
    """Change settings for one test and restore the cached Settings afterwards."""

    def apply(**values):
        for key, value in values.items():
            monkeypatch.setenv(key.upper(), value)
        get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def multi(factory, settings_env):
    settings_env(user_header="X-Forwarded-User")

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


def add_game(factory, igdb_id=1, name="Game"):
    with factory() as db:
        db.add(IGDBGame(igdb_id=igdb_id, name=name, raw_data={}))
        db.commit()


def test_each_user_gets_their_own_seeded_board(multi):
    alice = multi.get("/api/v1/board", headers=ALICE).json()
    assert len(alice["columns"]) == 7
    created = multi.post("/api/v1/columns", json={"name": "Alice only"}, headers=ALICE)
    assert created.status_code == 201
    bob = multi.get("/api/v1/board", headers=BOB).json()
    assert "Alice only" not in [c["name"] for c in bob["columns"]]
    assert len(bob["columns"]) == 7
    assert multi.get("/api/v1/me", headers=ALICE).json() == {"name": "alice@example.com", "multi_user": True}


def test_identity_is_case_insensitive(multi, factory):
    multi.get("/api/v1/board", headers={"X-Forwarded-User": "Alice@Example.com"})
    multi.get("/api/v1/board", headers={"X-Forwarded-User": "alice@example.COM"})
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_users_cannot_touch_each_others_rows(multi, factory):
    add_game(factory)
    columns = multi.get("/api/v1/board", headers=ALICE).json()["columns"]
    bob_columns = multi.get("/api/v1/board", headers=BOB).json()["columns"]
    with factory() as db:
        alice_id = db.scalar(select(User.id).where(User.external_id == "alice@example.com"))
        card = ensure_card(db, alice_id, db.get(IGDBGame, 1), columns[0]["id"])
        db.commit()
        card_id = card.id
    # Bob cannot read, edit, move or reorder Alice's things; they simply do not exist for him.
    assert multi.patch(f"/api/v1/cards/{card_id}", json={"notes": "x"}, headers=BOB).status_code == 404
    move = {"target_column_id": bob_columns[0]["id"]}
    assert multi.patch(f"/api/v1/cards/{card_id}/move", json=move, headers=BOB).status_code == 404
    assert multi.patch(f"/api/v1/columns/{columns[0]['id']}", json={"name": "pwned"}, headers=BOB).status_code == 404
    assert multi.delete(f"/api/v1/columns/{columns[0]['id']}", headers=BOB).status_code == 404
    # Alice cannot drop her own card into Bob's column either.
    own_move = {"target_column_id": bob_columns[0]["id"]}
    assert multi.patch(f"/api/v1/cards/{card_id}/move", json=own_move, headers=ALICE).status_code == 404
    # ...nor add a game into it.
    resp = multi.post("/api/v1/games", json={"igdb_id": 1, "column_id": bob_columns[0]["id"]}, headers=ALICE)
    assert resp.status_code == 400
    # Bob reordering with Alice's ids is rejected.
    ids = [c["id"] for c in columns]
    assert multi.put("/api/v1/columns/order", json={"column_ids": ids}, headers=BOB).status_code == 400
    # Alice's card is intact.
    detail = multi.get("/api/v1/games/1", headers=ALICE).json()
    assert detail["card"]["id"] == card_id
    assert multi.get("/api/v1/games/1", headers=BOB).json()["card"] is None


def test_same_game_can_be_on_two_boards(multi, factory):
    add_game(factory)
    multi.get("/api/v1/board", headers=ALICE)
    multi.get("/api/v1/board", headers=BOB)
    with factory() as db:
        for user in db.scalars(select(User)).all():
            assert ensure_card(db, user.id, db.get(IGDBGame, 1)) is not None
        db.commit()
        assert len(db.scalars(select(BoardCard)).all()) == 2


def test_identity_header_is_required_and_rejects_garbage(multi):
    assert multi.get("/api/v1/board").status_code == 401
    assert multi.get("/api/v1/board", headers={"X-Forwarded-User": "  "}).status_code == 401
    assert multi.get("/api/v1/board", headers={"X-Forwarded-User": "x" * 300}).status_code == 400
    # Probes must work without an identity.
    assert multi.get("/api/v1/health").status_code == 200
    assert multi.get("/api/v1/ready").status_code == 200


def test_proxy_secret_blocks_forged_headers(multi, settings_env):
    settings_env(trusted_proxy_secret="s3cret")
    assert multi.get("/api/v1/board", headers=ALICE).status_code == 403
    assert multi.get("/api/v1/board", headers={**ALICE, "X-Backlogg-Proxy-Secret": "wrong"}).status_code == 403
    assert multi.get("/api/v1/board", headers={**ALICE, "X-Backlogg-Proxy-Secret": "s3cret"}).status_code == 200


def test_allowed_users_list(multi, settings_env):
    settings_env(allowed_users="Alice@example.com, carol@example.com")
    assert multi.get("/api/v1/board", headers=ALICE).status_code == 200
    assert multi.get("/api/v1/board", headers=BOB).status_code == 403


def test_single_user_mode_ignores_headers(factory, settings_env):
    settings_env(user_header="")

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app) as client:
        assert client.get("/api/v1/me", headers=BOB).json() == {"name": "local", "multi_user": False}
    main.app.dependency_overrides.clear()


def test_cross_site_writes_are_refused(multi):
    evil = {**ALICE, "Origin": "https://evil.example"}
    assert multi.post("/api/v1/columns", json={"name": "x"}, headers=evil).status_code == 403
    ok = {**ALICE, "Origin": "http://localhost:5173"}
    assert multi.post("/api/v1/columns", json={"name": "x"}, headers=ok).status_code == 201
    assert multi.get("/api/v1/board", headers=evil).status_code == 200  # reads are not state-changing


def test_clearing_notes_with_null_does_not_500(multi, factory):
    add_game(factory)
    column = multi.get("/api/v1/board", headers=ALICE).json()["columns"][0]["id"]
    with factory() as db:
        uid = db.scalar(select(User.id))
        card_id = ensure_card(db, uid, db.get(IGDBGame, 1), column).id
        db.commit()
    assert multi.patch(f"/api/v1/cards/{card_id}", json={"notes": "hi"}, headers=ALICE).status_code == 200
    cleared = multi.patch(f"/api/v1/cards/{card_id}", json={"notes": None}, headers=ALICE)
    assert cleared.status_code == 200 and cleared.json()["notes"] == ""


def test_security_headers_present(multi):
    response = multi.get("/api/v1/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_steam_id_is_never_shared_but_api_key_can_be(factory, settings_env):
    settings_env(user_header="X-Forwarded-User", steam_api_key="shared-key", steam_id="76561198000000000")
    with factory() as db:
        assert credentials_for(db, 1, "steam") == {"api_key": "shared-key", "steam_id": ""}
    settings_env(user_header="")
    with factory() as db:
        assert credentials_for(db, 1, "steam")["steam_id"] == "76561198000000000"


def test_user_steam_id_with_shared_key_is_enough(multi, settings_env):
    settings_env(steam_api_key="shared-key")
    assert multi.get("/api/v1/integrations", headers=ALICE).json()["steam"] == {
        "configured": False,
        "steam_id_hint": None,
        "shared_key": True,
    }
    saved = multi.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=ALICE)
    assert saved.status_code == 200
    assert multi.get("/api/v1/integrations", headers=ALICE).json()["steam"]["configured"] is True
    assert multi.get("/api/v1/integrations", headers=BOB).json()["steam"]["configured"] is False


def test_stale_sync_does_not_block_new_syncs_but_fresh_one_does(multi, factory, settings_env, monkeypatch):
    settings_env(steam_api_key="shared-key")
    monkeypatch.setattr(main, "_run_sync_task", lambda run_id: None)
    multi.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=ALICE)
    with factory() as db:
        uid = db.scalar(select(User.id))
        stale = SyncRun(user_id=uid, platform="steam", status="running", summary={})
        stale.started_at = utcnow() - timedelta(hours=2)
        db.add(stale)
        db.commit()
        stale_id = stale.id
    first = multi.post("/api/v1/sync/steam", headers=ALICE)
    assert first.status_code == 202
    assert multi.post("/api/v1/sync/steam", headers=ALICE).status_code == 409
    runs = {r["id"]: r for r in multi.get("/api/v1/sync/runs", headers=ALICE).json()["runs"]}
    assert runs[stale_id]["status"] == "failed"
    # Bob cannot see Alice's runs.
    assert multi.get(f"/api/v1/sync/runs/{first.json()['id']}", headers=BOB).status_code == 404
    assert multi.get("/api/v1/sync/runs", headers=BOB).json()["runs"] == []


def test_upgrade_assigns_single_user_data_to_default_user(tmp_path):
    db_file = tmp_path / "legacy.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "DEFAULT_USER": "Owner@Example.com", "PATH": "/usr/bin:/bin"}

    def run(*args):
        subprocess.run([sys.executable, *args], cwd=BACKEND, env={**env, "PYTHONPATH": str(BACKEND)}, check=True,
                       capture_output=True)  # fmt: skip

    run("-m", "alembic", "upgrade", "0003_user_rating_1_to_5")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (5,'Old','{}','2026-01-01')")
        con.execute("INSERT INTO board_columns (id,name,position,created_at) VALUES (9,'Owned',1024,'2026-01-01')")
        con.execute(
            "INSERT INTO board_cards (igdb_id,column_id,position,notes,user_rating,created_at,updated_at)"
            " VALUES (5,9,1024,'keep me',4,'2026-01-01','2026-01-01')"
        )
        con.execute(
            "INSERT INTO steam_library_items (app_id,source_title,app_type,igdb_id,raw_data,first_seen_at,last_seen_at,"
            "updated_at) VALUES ('10','Old','game',5,'{}','2026-01-01','2026-01-01','2026-01-01')"
        )
        con.execute(
            "INSERT INTO integration_credentials (platform,encrypted_payload,updated_at) VALUES ('steam','x','2026-01-01')"
        )
    run("-m", "app.migrate")
    with sqlite3.connect(db_file) as con:
        owner = con.execute("SELECT id FROM users WHERE external_id='owner@example.com'").fetchone()[0]
        assert con.execute("SELECT user_id, notes, user_rating FROM board_cards").fetchall() == [(owner, "keep me", 4)]
        assert con.execute("SELECT user_id FROM board_columns WHERE id=9").fetchone() == (owner,)
        assert con.execute("SELECT user_id, app_id FROM steam_library_items").fetchall() == [(owner, "10")]
        assert con.execute("SELECT user_id, platform FROM integration_credentials").fetchall() == [(owner, "steam")]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        # The rebuilt board_cards still points at the renamed board_columns table.
        fks = {row[2] for row in con.execute("PRAGMA foreign_key_list(board_cards)")}
        assert fks == {"users", "igdb_games", "board_columns"}
