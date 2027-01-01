from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .board import ensure_card, link_item
from .models import BoardCard, BoardColumn, DismissedGame, IGDBGame
from .stores import STORES

PERSONAL_FIELDS = ("user_rating", "finish_date", "target", "target_price_cents")


def _card_of(db: Session, profile_id: int, igdb_id: int) -> BoardCard | None:
    return db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == igdb_id))


def _fill_gaps(target: Any, source: Any) -> None:
    for field in PERSONAL_FIELDS:
        if not getattr(target, field) and getattr(source, field):
            setattr(target, field, getattr(source, field))


def _earliest(*dates):
    return min((d for d in dates if d is not None), default=None)


def _merge_dismissal(card: BoardCard, dismissed: DismissedGame | None) -> None:
    if dismissed is None:
        return
    _fill_gaps(card, dismissed)
    card.notes = card.notes or dismissed.notes
    card.created_at = _earliest(card.created_at, dismissed.added_at)
    card.added_by_sync = card.added_by_sync and dismissed.added_by_sync


def _merge_into(kept: BoardCard, old: BoardCard, db: Session) -> None:
    _fill_gaps(kept, old)
    kept.notes = "\n\n".join(text for text in (old.notes, kept.notes) if text)
    kept.created_at = _earliest(kept.created_at, old.created_at)
    kept.hidden = kept.hidden and old.hidden
    kept.added_by_sync = kept.added_by_sync and old.added_by_sync
    kept.snoozed_until = max(filter(None, (kept.snoozed_until, old.snoozed_until)), default=None)
    pins = [pin for pin in (kept.up_next_position, old.up_next_position) if pin is not None]
    kept.up_next_position = None if kept.hidden or not pins else min(pins)
    column = db.get(BoardColumn, kept.column_id)
    if column is not None and column.name.casefold() == "wishlist":
        kept.column_id, kept.position = old.column_id, old.position
    db.delete(old)


def _dismiss(
    db: Session, profile_id: int, igdb_id: int, like: DismissedGame | None = None, added_by_sync: bool = False
) -> None:
    if db.get(DismissedGame, (profile_id, igdb_id)) is not None:
        return
    record = DismissedGame(profile_id=profile_id, igdb_id=igdb_id, added_by_sync=added_by_sync)
    if like is not None:
        record.notes, record.user_rating, record.finish_date = like.notes, like.user_rating, like.finish_date
        record.target, record.added_at = like.target, like.added_at
        record.target_price_cents = like.target_price_cents
        record.added_by_sync = like.added_by_sync
    db.add(record)


def rematch_game(db: Session, profile_id: int, old_igdb_id: int, game: IGDBGame) -> BoardCard | None:
    new_id = game.igdb_id
    if old_igdb_id == new_id:
        return _card_of(db, profile_id, new_id)
    for store in STORES:
        rows = db.scalars(
            select(store.model).where(store.model.profile_id == profile_id, store.model.igdb_id == old_igdb_id)
        ).all()
        for row in rows:
            link_item(db, row, game, "manual")
    old = _card_of(db, profile_id, old_igdb_id)
    moved_by_sync = old is not None and old.added_by_sync
    old_dismissed = db.get(DismissedGame, (profile_id, old_igdb_id))
    new_dismissed = db.get(DismissedGame, (profile_id, new_id))
    kept = _card_of(db, profile_id, new_id)
    if old is None and kept is None and old_dismissed is not None:
        _dismiss(db, profile_id, new_id, old_dismissed)
    elif old is None and kept is None:
        kept = ensure_card(db, profile_id, game, default_column="owned", explicit=True)
    elif old is not None and kept is None:
        try:
            with db.begin_nested():
                old.igdb_id = new_id
                db.flush()
            kept = old
            _merge_dismissal(kept, new_dismissed)
        except IntegrityError:
            kept = _card_of(db, profile_id, new_id)
            if kept is None:
                raise
    if old is not None and kept is not old:
        _merge_dismissal(kept, new_dismissed)
        _merge_into(kept, old, db)
    if new_dismissed is not None and kept is not None and new_dismissed in db:
        db.delete(new_dismissed)
    _dismiss(db, profile_id, old_igdb_id, added_by_sync=moved_by_sync)
    db.flush()
    return kept
