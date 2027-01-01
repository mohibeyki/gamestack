from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app import ephemeral, oauth_provider
from app.database import SessionLocal
from app.models import BoardCard, OAuthClient, utcnow
from tests.helpers import blocked_by_the_library_lock, seed_board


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
