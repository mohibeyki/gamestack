from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import BoardCard, BoardColumn, DismissedGame, GameRelationship, IGDBGame, Profile

DEFAULT_COLUMNS = ["Wishlist", "Owned", "Playing", "Playlist", "Finished", "Completed", "Gave up", "Not gonna bother"]

DLC_CATEGORIES = {1, 2, 4}


def create_profile(db: Session, user_id: int | None) -> Profile:
    profile = Profile(user_id=user_id)
    db.add(profile)
    db.flush()
    db.add_all(
        [
            BoardColumn(profile_id=profile.id, name=name, position=(i + 1) * 1024)
            for i, name in enumerate(DEFAULT_COLUMNS)
        ]
    )
    return profile


def is_dlc(game: IGDBGame) -> bool:
    try:
        category = int(game.raw_data.get("game_type", game.raw_data.get("category", 0)))
    except TypeError, ValueError:
        category = 0
    return category in DLC_CATEGORIES


def column_by_name(db: Session, profile_id: int, name: str) -> BoardColumn | None:
    return db.scalar(
        select(BoardColumn)
        .where(BoardColumn.profile_id == profile_id, func.lower(BoardColumn.name) == name.lower())
        .order_by(BoardColumn.position)
    )


def first_column(db: Session, profile_id: int) -> BoardColumn | None:
    return db.scalar(select(BoardColumn).where(BoardColumn.profile_id == profile_id).order_by(BoardColumn.position))


def _placement_column(db: Session, profile_id: int, default_column: str) -> BoardColumn:
    column = (
        column_by_name(db, profile_id, default_column)
        or (column_by_name(db, profile_id, "owned") if default_column.casefold() == "completed" else None)
        or first_column(db, profile_id)
    )
    if not column:
        column = BoardColumn(profile_id=profile_id, name=default_column.capitalize(), position=1024)
        db.add(column)
        db.flush()
    return column


def _end_position(db: Session, profile_id: int, column_id: int) -> int:
    last = db.scalar(
        select(BoardCard.position)
        .where(BoardCard.profile_id == profile_id, BoardCard.column_id == column_id)
        .order_by(BoardCard.position.desc())
        .limit(1)
    )
    return (last or 0) + 1024


def lock_library(db: Session, profile_id: int) -> None:
    db.connection().execute(select(Profile.id).where(Profile.id == profile_id).with_for_update(key_share=True))


def reindex(db: Session, profile_id: int, column_id: int) -> None:
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile_id, BoardCard.column_id == column_id)
        .order_by(BoardCard.position, BoardCard.id)
    ).all()
    for i, card in enumerate(cards, 1):
        card.position = i * 1024


def ensure_card(
    db: Session,
    profile_id: int,
    game: IGDBGame,
    column_id: int | None = None,
    default_column: str = "wishlist",
    promote_wishlist: bool = False,
    explicit: bool = False,
    by_sync: bool = False,
    restore: bool = False,
) -> BoardCard | None:
    column = db.get(BoardColumn, column_id) if column_id is not None else None
    if is_dlc(game):
        return None
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == game.igdb_id))
    if card:
        if promote_wishlist and not card.hidden:
            current = db.get(BoardColumn, card.column_id)
            if current is not None and current.name.casefold() == "wishlist":
                target = _placement_column(db, profile_id, default_column)
                if target.id != current.id:
                    card.column_id = target.id
                    card.position = _end_position(db, profile_id, target.id)
                    db.flush()
        return card
    dismissed = db.get(DismissedGame, (profile_id, game.igdb_id))
    if dismissed is not None and not explicit:
        return None
    if column is None:
        column = _placement_column(db, profile_id, default_column)
    card = BoardCard(
        profile_id=profile_id,
        igdb_id=game.igdb_id,
        column_id=column.id,
        position=_end_position(db, profile_id, column.id),
        added_by_sync=by_sync,
    )
    if dismissed is not None:
        card.notes, card.user_rating, card.finish_date = dismissed.notes, dismissed.user_rating, dismissed.finish_date
        card.target, card.target_price_cents = dismissed.target, dismissed.target_price_cents
        card.added_by_sync = restore and dismissed.added_by_sync
        if dismissed.added_at is not None:
            card.created_at = dismissed.added_at
    try:
        with db.begin_nested():
            db.add(card)
            db.flush()
    except IntegrityError:
        existing = db.scalar(
            select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == game.igdb_id)
        )
        if existing is None:
            raise
        if dismissed is not None:
            db.delete(dismissed)
            db.flush()
        return existing
    if dismissed is not None:
        db.delete(dismissed)
        db.flush()
    return card


def link_dlc_parent(db: Session, game: IGDBGame) -> None:
    parent: Any = game.raw_data.get("parent_game")
    if isinstance(parent, dict):
        parent = parent.get("id")
    if not parent or not db.get(IGDBGame, int(parent)):
        return
    parent_id = int(parent)
    exists = db.scalar(
        select(GameRelationship.id).where(
            GameRelationship.parent_igdb_id == parent_id, GameRelationship.child_igdb_id == game.igdb_id
        )
    )
    if not exists:
        db.add(GameRelationship(parent_igdb_id=parent_id, child_igdb_id=game.igdb_id, kind="dlc"))


def link_item(db: Session, row: Any, game: IGDBGame, method: str) -> None:
    row.igdb_id = game.igdb_id
    row.match_method = method
    row.app_type = "dlc" if is_dlc(game) else "game"
    link_dlc_parent(db, game)
