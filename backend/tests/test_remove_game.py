# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""Removing games from the library: DELETE /cards/{id}, POST /cards/delete, and syncs not re-adding them."""

import sqlite3
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, select

from app.database import Base
from app.models import BoardCard, DismissedGame, IGDBGame, Profile, SteamLibraryItem
from tests.test_mvp import client, seed_board, session_factory  # noqa: F401  (fixtures)
from tests.test_steam_wishlist import make_profile, run_sync, wish

BACKEND = Path(__file__).resolve().parents[1]


def card_id(factory, igdb_id):
    with factory() as db:
        return db.scalar(select(BoardCard.id).where(BoardCard.igdb_id == igdb_id))


def positions(factory, column_id):
    with factory() as db:
        return [
            (c.igdb_id, c.position)
            for c in db.scalars(select(BoardCard).where(BoardCard.column_id == column_id).order_by(BoardCard.position))
        ]


def test_delete_card_returns_204_reindexes_and_remembers(client, session_factory):
    wishlist, _, _ = seed_board(session_factory, client)
    client.patch(f"/api/v1/cards/{card_id(session_factory, 101)}", json={"notes": "good", "user_rating": 4})
    response = client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")
    assert response.status_code == 204 and response.content == b""
    assert positions(session_factory, wishlist) == [(102, 1024)]
    with session_factory() as db:
        row = db.get(DismissedGame, (db.scalar(select(Profile.id)), 101))
        assert row.notes == "good" and row.user_rating == 4
        assert db.get(IGDBGame, 101) is not None
    assert client.get("/api/v1/games/101").json()["card"] is None


def test_delete_unknown_card_is_404(client, session_factory):
    seed_board(session_factory, client)
    assert client.delete("/api/v1/cards/9999").status_code == 404


def test_other_profiles_cards_are_untouchable(client, session_factory):
    seed_board(session_factory, client)
    mine = [card_id(session_factory, 101), card_id(session_factory, 102)]
    with session_factory() as db:
        other = Profile(name="Other", name_key="other")
        db.add(other)
        db.commit()
        other_id = other.id
    headers = {"X-Gamestack-Profile": str(other_id)}
    assert client.delete(f"/api/v1/cards/{mine[0]}", headers=headers).status_code == 404
    assert client.post("/api/v1/cards/delete", json={"card_ids": mine}, headers=headers).status_code == 404
    assert card_id(session_factory, 101) == mine[0]
    with session_factory() as db:
        assert db.scalars(select(DismissedGame)).all() == []


def test_bulk_delete_is_all_or_nothing(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    a, b, c = (card_id(session_factory, i) for i in (101, 102, 103))
    assert client.post("/api/v1/cards/delete", json={"card_ids": [a, 9999]}).status_code == 404
    assert client.post("/api/v1/cards/delete", json={"card_ids": [a, a]}).status_code == 400
    assert client.post("/api/v1/cards/delete", json={"card_ids": []}).status_code == 422
    assert client.post("/api/v1/cards/delete", json={"card_ids": list(range(1, 502))}).status_code == 422
    assert card_id(session_factory, 101) == a
    response = client.post("/api/v1/cards/delete", json={"card_ids": [a, c]})
    assert response.status_code == 204
    assert positions(session_factory, wishlist) == [(102, 1024)]
    assert positions(session_factory, owned) == []
    with session_factory() as db:
        assert {d.igdb_id for d in db.scalars(select(DismissedGame))} == {101, 103}
    assert card_id(session_factory, 102) == b


def test_board_stats_export_and_review_cope_with_a_removed_game(client, session_factory):
    seed_board(session_factory, client)
    client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")
    board = client.get("/api/v1/board").json()
    assert sum(len(c["cards"]) for c in board["columns"]) == 2
    for path in (
        "/api/v1/stats",
        "/api/v1/export.json",
        "/api/v1/export.csv",
        "/api/v1/review/2026",
        "/api/v1/upcoming",
    ):
        assert client.get(path).status_code == 200, path
    assert "Alpha" not in client.get("/api/v1/export.csv").text


def test_adding_again_clears_the_dismissal_and_restores_personal_fields(client, session_factory, monkeypatch):
    wishlist, owned, _ = seed_board(session_factory, client)
    client.patch(f"/api/v1/cards/{card_id(session_factory, 101)}", json={"notes": "n", "finish_date": "2026-01-02"})
    client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")

    def fake_add(db, profile_id, igdb_id):
        return db.get(IGDBGame, igdb_id)

    import app.main as main

    monkeypatch.setattr(main, "add_game_by_id", fake_add)
    response = client.post("/api/v1/games", json={"igdb_id": 101, "column_id": owned})
    assert response.status_code == 201 and response.json()["card_id"]
    with session_factory() as db:
        assert db.scalars(select(DismissedGame)).all() == []
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101))
        assert card.column_id == owned and card.notes == "n" and card.finish_date.isoformat() == "2026-01-02"


def test_a_steam_sync_does_not_re_add_a_removed_game_but_keeps_the_store_item(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        owned = [{"appid": 10, "name": "Game 501", "playtime_forever": 30}]
        run_sync(db, uid, monkeypatch, wishlist=[], owned=owned, igdb_map={"10": 501})
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 501))
        assert card is not None
        db.add(DismissedGame(profile_id=uid, igdb_id=501))
        db.delete(card)
        db.commit()
        owned[0]["playtime_forever"] = 90
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[], owned=owned, igdb_map={"10": 501})
        assert run.status == "completed"
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 501)) is None
        item = db.get(SteamLibraryItem, (uid, "10"))
        assert item.igdb_id == 501 and item.playtime_forever == 90
        assert db.get(DismissedGame, (uid, 501)) is not None


def test_the_wishlist_does_not_re_add_a_removed_game(session_factory, monkeypatch):
    with session_factory() as db:
        uid, _ = make_profile(db)
        run_sync(db, uid, monkeypatch, wishlist=[wish(10), wish(20)], igdb_map={"10": 501, "20": 502})
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 501))
        db.add(DismissedGame(profile_id=uid, igdb_id=501))
        db.delete(card)
        db.commit()
        run, _ = run_sync(db, uid, monkeypatch, wishlist=[wish(10), wish(20)], igdb_map={"10": 501, "20": 502})
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 501)) is None
        assert run.summary["wishlist_added"] == 0


def test_a_manual_store_match_counts_as_wanting_the_game(client, session_factory):
    from app.board import ensure_card

    seed_board(session_factory, client)
    client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")
    with session_factory() as db:
        profile_id = db.scalar(select(Profile.id))
        game = db.get(IGDBGame, 101)
        assert ensure_card(db, profile_id, game, default_column="owned") is None
        assert ensure_card(db, profile_id, game, default_column="owned", explicit=True) is not None
        db.commit()
        assert db.scalars(select(DismissedGame)).all() == []


def test_deleting_a_profile_removes_its_dismissals(client, session_factory):
    seed_board(session_factory, client)
    client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")
    with session_factory() as db:
        pid = db.scalar(select(Profile.id))
    assert client.delete(f"/api/v1/profiles/{pid}").status_code == 204
    with session_factory() as db:
        assert db.scalars(select(DismissedGame)).all() == []


def test_migration_0015_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0014_steam_wishlist")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        table = "dismissed_games"
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns(table)},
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
        con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (5,'G','{}','2026-01-01')")
        con.execute("INSERT INTO dismissed_games (profile_id,igdb_id,dismissed_at) VALUES (1,5,'2026-01-01')")
        assert con.execute("SELECT notes FROM dismissed_games").fetchone() == ("",)
        con.execute("DELETE FROM profiles")
        assert con.execute("SELECT COUNT(*) FROM dismissed_games").fetchone() == (0,)
    alembic("downgrade", "0014_steam_wishlist")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='dismissed_games'").fetchone()


def test_adding_again_restores_the_original_added_date(client, session_factory, monkeypatch):
    from datetime import datetime, timezone

    _, owned, _ = seed_board(session_factory, client)
    original = datetime(2024, 5, 6, 7, tzinfo=timezone.utc)
    with session_factory() as db:
        db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101)).created_at = original
        db.commit()
    client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")
    with session_factory() as db:
        assert db.scalar(select(DismissedGame.added_at)).replace(tzinfo=timezone.utc) == original
    import app.main as main

    monkeypatch.setattr(main, "add_game_by_id", lambda db, profile_id, igdb_id: db.get(IGDBGame, igdb_id))
    assert client.post("/api/v1/games", json={"igdb_id": 101, "column_id": owned}).status_code == 201
    with session_factory() as db:
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101))
        assert card.created_at.replace(tzinfo=timezone.utc) == original


def test_a_dismissal_does_not_outlive_its_card_after_a_lost_race(client, session_factory):
    from app.board import ensure_card

    wishlist, _, _ = seed_board(session_factory, client)
    client.delete(f"/api/v1/cards/{card_id(session_factory, 101)}")
    with session_factory() as db:
        profile_id = db.scalar(select(Profile.id))
        game = db.get(IGDBGame, 101)
        # A concurrent request creates the card between our lookup and our insert.
        db.add(BoardCard(profile_id=profile_id, igdb_id=101, column_id=wishlist, position=9999))
        db.flush()
        real = db.scalar
        calls = []

        def blind_first(*args, **kwargs):
            calls.append(1)
            return None if len(calls) == 1 else real(*args, **kwargs)

        db.scalar = blind_first
        card = ensure_card(db, profile_id, game, wishlist, explicit=True)
        db.scalar = real
        assert card is not None and card.position == 9999
        db.commit()
        assert db.scalars(select(DismissedGame)).all() == []


def _dismissed_game(session_factory, client, igdb_id=101):
    seed_board(session_factory, client)
    client.delete(f"/api/v1/cards/{card_id(session_factory, igdb_id)}")
    with session_factory() as db:
        return db.scalar(select(Profile.id)), db.get(IGDBGame, igdb_id)


def test_a_new_steam_store_row_matching_a_removed_game_creates_no_card(client, session_factory):
    from app.board import ensure_card, link_item

    profile_id, game = _dismissed_game(session_factory, client)
    with session_factory() as db:
        row = SteamLibraryItem(profile_id=profile_id, app_id="77", source_title="Alpha")
        db.add(row)
        link_item(db, row, game, "exact_title")
        ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
        db.commit()
        assert row.igdb_id == 101
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101)) is None
        assert db.get(DismissedGame, (profile_id, 101)) is not None


def test_a_new_psn_store_row_matching_a_removed_game_creates_no_card(client, session_factory):
    from app.board import ensure_card, link_item
    from app.models import PSNLibraryItem

    profile_id, game = _dismissed_game(session_factory, client)
    with session_factory() as db:
        row = PSNLibraryItem(profile_id=profile_id, title_id="PPSA1", source_title="Alpha")
        db.add(row)
        link_item(db, row, game, "exact_title")
        ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
        db.commit()
        assert row.igdb_id == 101
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101)) is None
        assert db.get(DismissedGame, (profile_id, 101)) is not None


def test_a_new_gog_store_row_matching_a_removed_game_creates_no_card(client, session_factory):
    from app.board import ensure_card, link_item
    from app.models import GOGLibraryItem

    profile_id, game = _dismissed_game(session_factory, client)
    with session_factory() as db:
        row = GOGLibraryItem(profile_id=profile_id, product_id="9", source_title="Alpha")
        db.add(row)
        link_item(db, row, game, "exact_title")
        ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
        db.commit()
        assert row.igdb_id == 101
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101)) is None
        assert db.get(DismissedGame, (profile_id, 101)) is not None
