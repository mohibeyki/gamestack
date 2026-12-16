"""GET /out-now: Wishlist games released on an exact day in the last 14 days."""

from datetime import date

from sqlalchemy import select

from app import upcoming
from app.models import BoardCard, BoardColumn, IGDBGame
from tests.helpers import seed_board
from tests.test_upcoming import PC, release

TODAY = date(2026, 12, 15)


def put_game(db, profile_id, column, igdb_id, name, when, fmt=0):
    entry = release(when, PC, fmt)
    db.add(
        IGDBGame(
            igdb_id=igdb_id, name=name, slug=name.lower(), release_date=date(*when), raw_data={"release_dates": [entry]}
        )
    )
    db.flush()
    db.add(BoardCard(profile_id=profile_id, igdb_id=igdb_id, column_id=column.id, position=1))


def test_only_wishlisted_day_precise_releases_in_the_window(client, session_factory, monkeypatch):
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)
    seed_board(session_factory, client)
    with session_factory() as db:
        profile_id = db.scalar(select(BoardCard.profile_id))
        wishlist, owned = (
            db.scalar(select(BoardColumn).where(BoardColumn.profile_id == profile_id, BoardColumn.name == name))
            for name in ("Wishlist", "Owned")
        )
        put_game(db, profile_id, wishlist, 201, "Today", (2026, 12, 15))
        put_game(db, profile_id, wishlist, 202, "Fortnight", (2026, 12, 1))
        put_game(db, profile_id, wishlist, 203, "Too old", (2026, 11, 30))
        put_game(db, profile_id, wishlist, 204, "Tomorrow", (2026, 12, 16))
        put_game(db, profile_id, wishlist, 205, "Month only", (2026, 12, 1), fmt=1)
        put_game(db, profile_id, owned, 206, "Owned already", (2026, 12, 10))
        db.commit()
    cards = client.get("/api/v1/out-now?today=2026-12-15").json()["cards"]
    assert [card["game"]["name"] for card in cards] == ["Today", "Fortnight"]
