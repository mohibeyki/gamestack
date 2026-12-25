from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app import ephemeral, igdb, library, oauth_provider, oauth_server
from app.database import SessionLocal
from app.models import BoardCard, IGDBGame, OAuthClient, OAuthGrant, Profile, utcnow
from tests.helpers import seed_board
from tests.test_mcp import HADES, call, local, raw_post  # noqa: F401
from tests.test_oauth_server import Flow, app_client, flow  # noqa: F401

HELD_SECONDS = 0.4


def blocked_by_the_library_lock(action):
    with ThreadPoolExecutor(1) as pool, SessionLocal() as holder:
        library.lock_library(holder, holder.scalar(select(Profile.id)))
        running = pool.submit(action)
        try:
            running.result(HELD_SECONDS)
            waited = False
        except TimeoutError:
            waited = True
        holder.rollback()
        running.result(10)
    return waited


@pytest.mark.parametrize(
    "request_for",
    [
        lambda card, column, columns: ("POST", "cards/move", {"card_ids": [card], "target_column_id": column}),
        lambda card, column, columns: ("PATCH", f"cards/{card}/move", {"target_column_id": column}),
        lambda card, column, columns: ("POST", "cards/delete", {"card_ids": [card]}),
        lambda card, column, columns: ("DELETE", f"cards/{card}", None),
        lambda card, column, columns: ("POST", "cards/hidden", {"card_ids": [card], "hidden": True}),
        lambda card, column, columns: ("POST", "cards/clear-finish-date", {"card_ids": [card]}),
        lambda card, column, columns: ("PUT", "columns/order", {"column_ids": columns}),
    ],
    ids=["move-many", "move-one", "delete-many", "delete-one", "hide", "clear-finish-date", "order-columns"],
)
def test_web_writes_wait_for_the_library_lock(client, session_factory, request_for):
    _, owned, _ = seed_board(session_factory, client)
    columns = [column["id"] for column in client.get("/api/v1/board").json()["columns"]]
    with session_factory() as db:
        card = db.scalar(select(BoardCard.id).limit(1))
    method, path, body = request_for(card, owned, columns)

    def action():
        client.request(method, f"/api/v1/{path}", json=body).raise_for_status()

    assert blocked_by_the_library_lock(action)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("move_games", {"igdb_ids": [HADES], "status": "Playing"}),
        ("set_hidden", {"igdb_ids": [HADES], "hidden": True}),
        ("set_up_next", {"igdb_ids": [HADES]}),
        ("fix_match", {"igdb_id": HADES, "new_igdb_id": 90}),
    ],
)
def test_tool_writes_wait_for_the_library_lock(local, factory, monkeypatch, tool, arguments):  # noqa: F811
    monkeypatch.setattr(igdb, "is_configured", lambda: True)
    monkeypatch.setattr(
        library, "add_game_by_id", lambda db, ref: db.merge(IGDBGame(igdb_id=ref, name="New", raw_data={}))
    )

    def action():
        assert not call(tool, arguments).is_error

    assert blocked_by_the_library_lock(action)


@pytest.mark.parametrize("cleanup", [lambda: ephemeral.keep_newest("kind:", 1), ephemeral.purge])
def test_ephemeral_cleanup_skips_rows_that_are_locked(cleanup):
    for name in ("a", "b", "c"):
        ephemeral.put(f"kind:{name}", 1, 60)
    with SessionLocal() as db:
        db.execute(text("UPDATE ephemeral_state SET expires_at = now() - interval '1 second' WHERE key < 'kind:c'"))
        db.commit()
    with ThreadPoolExecutor(1) as pool, SessionLocal() as holder:
        holder.execute(text("SELECT key FROM ephemeral_state WHERE key = 'kind:a' FOR UPDATE"))
        running = pool.submit(cleanup)
        try:
            running.result(5)
        finally:
            holder.rollback()


def test_client_cleanup_skips_rows_that_are_locked(monkeypatch):
    monkeypatch.setattr(oauth_provider, "MAX_UNUSED_CLIENTS", 1)
    with SessionLocal() as db:
        db.add(OAuthClient(client_id="old", name="Old", redirect_uris=[], created_at=utcnow() - timedelta(days=1)))
        db.commit()
    with ThreadPoolExecutor(1) as pool, SessionLocal() as holder:
        holder.scalar(select(OAuthClient).where(OAuthClient.client_id == "old").with_for_update())
        running = pool.submit(oauth_provider._save_client, "new", "New", [])
        try:
            running.result(5)
        finally:
            holder.rollback()


def test_a_grant_revoked_during_a_request_answers_401(alice, flow, monkeypatch):  # noqa: F811
    access = flow.tokens(alice)["access_token"]
    with SessionLocal() as db:
        db.scalar(select(OAuthGrant)).last_used_at = utcnow() - timedelta(hours=1)
        db.commit()
    real_aware = oauth_server.aware

    def revoke_then_compare(value):
        with SessionLocal() as db:
            db.delete(db.scalar(select(OAuthGrant)))
            db.commit()
        return real_aware(value)

    monkeypatch.setattr(oauth_server, "aware", revoke_then_compare)

    assert raw_post({"Authorization": f"Bearer {access}"}).status_code == 401
