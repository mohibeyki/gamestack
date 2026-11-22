"""Board logic shared by the API and the store-sync code. Every function is scoped to one user."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import BoardCard, BoardColumn, GameRelationship, IGDBGame

DEFAULT_COLUMNS = ["Wishlist", "Owned", "Playlist", "Finished", "Completed", "Gave up", "Not gonna bother"]
# IGDB categories 1, 2 and 4 describe DLC / expansion content.
DLC_CATEGORIES = {1, 2, 4}


def seed_profile_board(db: Session, profile_id: int) -> None:
    db.add_all(
        [
            BoardColumn(profile_id=profile_id, name=name, position=(i + 1) * 1024)
            for i, name in enumerate(DEFAULT_COLUMNS)
        ]
    )


def is_dlc(game: IGDBGame) -> bool:
    try:
        category = int(game.raw_data.get("game_type", game.raw_data.get("category", 0)))
    except (TypeError, ValueError):
        category = 0
    return category in DLC_CATEGORIES


def column_by_name(db: Session, profile_id: int, name: str) -> BoardColumn | None:
    return db.scalar(
        select(BoardColumn)
        .where(BoardColumn.profile_id == profile_id, BoardColumn.name.ilike(name))
        .order_by(BoardColumn.position)
    )


def first_column(db: Session, profile_id: int) -> BoardColumn | None:
    return db.scalar(select(BoardColumn).where(BoardColumn.profile_id == profile_id).order_by(BoardColumn.position))


def ensure_card(
    db: Session, profile_id: int, game: IGDBGame, column_id: int | None = None, default_column: str = "wishlist"
) -> BoardCard | None:
    """Return the user's card for a game, creating it if needed. DLC never gets a card of its own.

    An existing card is never moved, so syncs cannot reset a user's placement or personal fields.
    """
    column: BoardColumn | None = None
    if column_id is not None:
        column = db.get(BoardColumn, column_id)
        if not column or column.profile_id != profile_id:
            raise HTTPException(status_code=400, detail="Choose a valid board column")
    if is_dlc(game):
        return None
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == game.igdb_id))
    if card:
        return card
    if column is None:
        column = (
            column_by_name(db, profile_id, default_column)
            # "Completed" is optional: a profile that renamed it gets the next best place, not the Wishlist.
            or (column_by_name(db, profile_id, "owned") if default_column.casefold() == "completed" else None)
            or first_column(db, profile_id)
        )
        if not column:
            column = BoardColumn(profile_id=profile_id, name=default_column.capitalize(), position=1024)
            db.add(column)
            db.flush()
    last = db.scalar(
        select(BoardCard.position)
        .where(BoardCard.profile_id == profile_id, BoardCard.column_id == column.id)
        .order_by(BoardCard.position.desc())
        .limit(1)
    )
    card = BoardCard(profile_id=profile_id, igdb_id=game.igdb_id, column_id=column.id, position=(last or 0) + 1024)
    try:
        # A savepoint, so losing a race against a concurrent sync only undoes this insert, not the whole run.
        with db.begin_nested():
            db.add(card)
            db.flush()  # Also makes the card visible to later duplicate lookups in the same transaction.
    except IntegrityError:
        existing = db.scalar(
            select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == game.igdb_id)
        )
        if existing is None:
            raise
        return existing
    return card


def link_dlc_parent(db: Session, game: IGDBGame) -> None:
    """Record parent -> DLC when IGDB says the game is a child of a game we already store."""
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
