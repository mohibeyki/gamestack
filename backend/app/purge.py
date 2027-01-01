from __future__ import annotations

from collections.abc import Callable

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from . import xbox
from .board import lock_library, reindex
from .integrations import credentials_for, profile_user_id
from .models import (
    Achievement,
    BoardCard,
    BoardColumn,
    IntegrationCredential,
    PlaytimeSnapshot,
    SteamWishlistItem,
    SyncRun,
)

STATUSES_SET_BY_SYNC = ("wishlist", "owned", "completed")


def purge_store(db: Session, profile_id: int, name: str) -> None:
    from .stores import STORES_BY_NAME

    db.execute(delete(SyncRun).where(SyncRun.profile_id == profile_id, SyncRun.platform == name))
    if name != "steam":
        db.execute(
            delete(IntegrationCredential).where(
                IntegrationCredential.profile_id == profile_id, IntegrationCredential.platform == name
            )
        )
    if name == "xbox":
        xbox.forget_session(profile_id)
    items = [STORES_BY_NAME[name].model, *([SteamWishlistItem] if name == "steam" else [])]
    released: set[int | None] = set()
    for model in items:
        released.update(db.scalars(delete(model).where(model.profile_id == profile_id).returning(model.igdb_id)))
    for model in (Achievement, PlaytimeSnapshot):
        db.execute(delete(model).where(model.profile_id == profile_id, model.store == name))
    _delete_untouched_cards(db, profile_id, released - {None})


def _delete_untouched_cards(db: Session, profile_id: int, released: set[int]) -> None:
    from .stores import STORES

    still_referenced = [
        select(model.igdb_id).where(model.profile_id == profile_id, model.igdb_id.is_not(None))
        for model in (*(store.model for store in STORES), SteamWishlistItem)
    ]
    sync_columns = select(BoardColumn.id).where(
        BoardColumn.profile_id == profile_id, func.lower(BoardColumn.name).in_(STATUSES_SET_BY_SYNC)
    )
    wishlist_columns = select(BoardColumn.id).where(
        BoardColumn.profile_id == profile_id, func.lower(BoardColumn.name) == "wishlist"
    )
    columns = db.scalars(
        delete(BoardCard)
        .where(
            BoardCard.profile_id == profile_id,
            BoardCard.igdb_id.in_(released),
            *(BoardCard.igdb_id.not_in(referenced) for referenced in still_referenced),
            BoardCard.added_by_sync,
            BoardCard.column_id.in_(sync_columns),
            BoardCard.notes == "",
            BoardCard.user_rating.is_(None),
            BoardCard.finish_date.is_(None),
            BoardCard.target.is_(None),
            or_(BoardCard.target_price_cents.is_(None), BoardCard.column_id.not_in(wishlist_columns)),
            BoardCard.up_next_position.is_(None),
            BoardCard.hidden.is_(False),
        )
        .returning(BoardCard.column_id)
    ).all()
    for column_id in set(columns):
        reindex(db, profile_id, column_id)
    db.flush()


def replace_account(db: Session, profile_id: int, name: str, previous: str | None, current: str | None) -> None:
    if previous and current and previous != current:
        purge_store(db, profile_id, name)


def connect_account(
    db: Session,
    profile_id: int,
    name: str,
    account_id: str | None,
    link: Callable[[int], bool],
    id_key: str = "account_id",
) -> None:
    lock_library(db, profile_id)
    user_id = profile_user_id(db, profile_id)
    if user_id is None:
        previous = credentials_for(db, profile_id, name).get(id_key)
        replace_account(db, profile_id, name, previous, account_id)
    elif link(user_id):
        purge_store(db, profile_id, name)


def disconnect_account(db: Session, profile_id: int, name: str, model: type) -> None:
    lock_library(db, profile_id)
    user_id = profile_user_id(db, profile_id)
    linked = user_id is not None and db.execute(delete(model).where(model.user_id == user_id)).rowcount > 0
    if linked or credentials_for(db, profile_id, name):
        purge_store(db, profile_id, name)
    db.commit()
