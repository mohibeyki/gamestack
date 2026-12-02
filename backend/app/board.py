"""Board logic shared by the API and the store-sync code. Every function is scoped to one user."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import BoardCard, BoardColumn, DismissedGame, GameRelationship, IGDBGame, Profile

DEFAULT_COLUMNS = ["Wishlist", "Owned", "Playing", "Playlist", "Finished", "Completed", "Gave up", "Not gonna bother"]
# IGDB categories 1, 2 and 4 describe DLC / expansion content.
DLC_CATEGORIES = {1, 2, 4}


def create_profile(db: Session, user_id: int | None) -> Profile:
    """A new library with the default board columns (flushed, not committed)."""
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
    except (TypeError, ValueError):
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
        # "Completed" is optional: a profile that renamed it gets the next best place, not the Wishlist.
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


def ensure_card(
    db: Session,
    profile_id: int,
    game: IGDBGame,
    column_id: int | None = None,
    default_column: str = "wishlist",
    promote_wishlist: bool = False,
    explicit: bool = False,
) -> BoardCard | None:
    """Return the user's card for a game, creating it if needed. DLC never gets a card of its own.

    An existing card is never moved, so syncs cannot reset a user's placement or personal fields. The one
    exception is promote_wishlist (set when a store reports the game as owned): a card sitting in the
    status named "Wishlist" moves to the end of default_column; a card anywhere else stays put.
    A hidden card is returned as it is: it stays hidden and keeps its status (no sync unhides or promotes it,
    and no second card is made, since a profile has one card per game).

    A game the profile removed from its library (a DismissedGame row) is not re-added by a sync: this returns
    None. Callers acting on the user's own request pass explicit=True, which creates the card, restores its
    rating, notes, finish date and target, and clears the dismissal.
    """
    column = db.get(BoardColumn, column_id) if column_id is not None else None  # the caller checked it is theirs
    if is_dlc(game):
        return None
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == game.igdb_id))
    if card:
        if promote_wishlist and not card.hidden:  # a hidden card keeps its status, so unhiding restores it exactly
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
    )
    if dismissed is not None:
        card.notes, card.user_rating, card.finish_date = dismissed.notes, dismissed.user_rating, dismissed.finish_date
        card.target = dismissed.target
        if dismissed.added_at is not None:
            card.created_at = dismissed.added_at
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
        if dismissed is not None:  # the winner of the race made the card, so the dismissal must not outlive it
            db.delete(dismissed)
            db.flush()
        return existing
    if dismissed is not None:
        db.delete(dismissed)
        db.flush()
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


def link_item(db: Session, row: Any, game: IGDBGame, method: str) -> None:
    """Record that a store item is this IGDB game (and whether it is DLC, nested under its base game)."""
    row.igdb_id = game.igdb_id
    row.match_method = method
    row.app_type = "dlc" if is_dlc(game) else "game"
    link_dlc_parent(db, game)
