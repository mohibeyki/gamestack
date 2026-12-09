"""Changing which IGDB game a library entry is: store items and the card move together."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .board import link_item
from .models import BoardCard, DismissedGame, IGDBGame
from .stores import STORES


def _card_of(db: Session, profile_id: int, igdb_id: int) -> BoardCard | None:
    return db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == igdb_id))


def rematch_game(db: Session, profile_id: int, old_igdb_id: int, game: IGDBGame) -> BoardCard | None:
    """Link every store item of the profile that points at the old game to the new one, as a manual match (syncs
    only match items without a game, so it stays). The old card moves to the new game with all its fields. When the
    profile already has a card for the new game, that card stays and takes the old card's rating, notes, finish
    date and target where it has none. Returns the card of the new game, if any."""
    if old_igdb_id == game.igdb_id:
        return _card_of(db, profile_id, game.igdb_id)
    for store in STORES:
        rows = db.scalars(
            select(store.model).where(store.model.profile_id == profile_id, store.model.igdb_id == old_igdb_id)
        ).all()
        for row in rows:
            link_item(db, row, game, "manual")
    old = _card_of(db, profile_id, old_igdb_id)
    dismissed = db.get(DismissedGame, (profile_id, game.igdb_id))
    if dismissed is not None:
        db.delete(dismissed)
    kept = _card_of(db, profile_id, game.igdb_id)
    if old is None:
        db.flush()
        return kept
    if kept is None:
        old.igdb_id = game.igdb_id
        db.flush()
        return old
    for field in ("user_rating", "notes", "finish_date", "target"):
        if not getattr(kept, field) and getattr(old, field):
            setattr(kept, field, getattr(old, field))
    db.delete(old)
    db.flush()
    return kept
