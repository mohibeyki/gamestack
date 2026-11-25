# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""API polish: UTC timestamps with an offset, date-only fields, and the full card on move."""

from datetime import date, datetime, timezone

from sqlalchemy import select

from app.models import BoardCard, IGDBGame, SteamLibraryItem, SyncRun, iso_utc
from tests.test_mvp import client, seed_board, session_factory  # noqa: F401  (fixtures)


def test_iso_utc_always_has_an_offset():
    assert iso_utc(None) is None
    assert iso_utc(datetime(2026, 11, 25, 2, 51, 7, 37487)) == "2026-11-25T02:51:07.037487+00:00"
    assert iso_utc(datetime(2026, 11, 25, 2, 51, 7, tzinfo=timezone.utc)) == "2026-11-25T02:51:07+00:00"


def test_store_and_sync_timestamps_are_utc_with_offset_and_dates_stay_dates(client, session_factory):
    seed_board(session_factory, client)
    with session_factory() as db:
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101))
        card.finish_date = date(2024, 5, 6)
        db.get(IGDBGame, 101).release_date = date(2020, 1, 2)
        db.add(
            SteamLibraryItem(
                profile_id=card.profile_id,
                app_id="1",
                source_title="Alpha",
                igdb_id=101,
                playtime_forever=60,
                last_played_at=datetime(2026, 1, 2, 3, 4, 5),
            )
        )
        db.add(
            SyncRun(
                profile_id=card.profile_id,
                platform="steam",
                status="completed",
                started_at=datetime(2026, 1, 2, 3, 4, 5),
                finished_at=datetime(2026, 1, 2, 3, 5, 5),
            )
        )
        db.commit()
    board = client.get("/api/v1/board").json()
    alpha = next(c for col in board["columns"] for c in col["cards"] if c["igdb_id"] == 101)
    assert alpha["finish_date"] == "2024-05-06"
    assert alpha["game"]["release_date"] == "2020-01-02"
    assert alpha["stores"][0]["last_played_at"] == "2026-01-02T03:04:05+00:00"
    run = client.get("/api/v1/sync/runs").json()
    run = run["runs"][0] if isinstance(run, dict) else run[0]
    assert run["started_at"] == "2026-01-02T03:04:05+00:00"
    assert run["finished_at"] == "2026-01-02T03:05:05+00:00"


def test_move_returns_the_full_card_and_keeps_old_fields(client, session_factory):
    wishlist_id, owned_id, _ = seed_board(session_factory, client)
    with session_factory() as db:
        alpha_id = db.scalar(select(BoardCard.id).where(BoardCard.igdb_id == 101))
    body = client.patch(f"/api/v1/cards/{alpha_id}/move", json={"target_column_id": owned_id}).json()
    assert body["ok"] is True and body["card_id"] == alpha_id
    assert body["column_id"] == owned_id and body["position"] > 0
    card = body["card"]
    board = client.get("/api/v1/board").json()
    expected = next(c for col in board["columns"] for c in col["cards"] if c["id"] == alpha_id)
    assert card == expected
    assert card["position"] == body["position"]


def test_unknown_store_is_a_404_on_every_store_route(client, session_factory):
    seed_board(session_factory, client)
    assert client.get("/api/v1/sync/nope/items").status_code == 404
    assert client.get("/api/v1/sync/nope/unmatched").status_code == 404
    patch = client.patch("/api/v1/sync/nope/items/1/classification", json={"app_type": "game"})
    assert patch.status_code == 404
    assert client.post("/api/v1/sync/nope/items/1/match", json={"igdb_id": 1}).status_code == 404
