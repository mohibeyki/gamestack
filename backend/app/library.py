from __future__ import annotations

from collections.abc import Collection
from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, defer, joinedload

from . import achievements as achievement_data
from . import completion as completion_data
from . import deals
from . import progress as progress_data
from . import upcoming as upcoming_data
from .board import ensure_card, is_dlc, lock_library, reindex
from .igdb import IGDBError, add_game_by_id, add_game_by_slug, release_date_of, search_games
from .models import (
    BoardCard,
    BoardColumn,
    GameRelationship,
    IGDBGame,
    Profile,
    visible_cards,
)
from .rematch import rematch_game
from .schemas import ManualMatch
from .stores import STORES
from .util import https_url


def owned_or_404(db: Session, model: type, key: int, profile: Profile, label: str):
    row = db.get(model, key)
    if row is None or row.profile_id != profile.id:
        raise HTTPException(404, f"{label} not found")
    return row


def hours(seconds: int | None) -> float | None:
    return round(seconds / 3600, 1) if seconds else None


def _time_to_beat(game: IGDBGame) -> dict[str, Any] | None:
    values = {"hastily": game.ttb_hastily, "normally": game.ttb_normally, "completely": game.ttb_completely}
    if not any(values.values()):
        return None
    return {**{key: hours(value) for key, value in values.items()}, "count": game.ttb_count}


def beat_seconds(game: IGDBGame) -> int | None:
    return game.ttb_normally or game.ttb_hastily or game.ttb_completely or None


def game_summary(game: IGDBGame) -> dict[str, Any]:
    return {
        "igdb_id": game.igdb_id,
        "name": game.name,
        "slug": game.slug,
        "cover_url": https_url(game.cover_url),
        "aggregated_rating": game.aggregated_rating,
        "release_date": game.release_date.isoformat() if game.release_date else None,
        "time_to_beat": _time_to_beat(game),
    }


def stores_by_game(
    db: Session, profile_id: int, igdb_ids: Collection[int] | None = None
) -> dict[int, list[dict[str, Any]]]:
    stores: dict[int, list[dict[str, Any]]] = {}
    if igdb_ids is not None and not igdb_ids:
        return stores
    for store in STORES:
        model = store.model
        query = select(model).where(model.profile_id == profile_id, model.igdb_id.is_not(None))
        if igdb_ids is not None:
            query = query.where(model.igdb_id.in_(igdb_ids))
        if not store.needs_raw:
            query = query.options(defer(model.raw_data))
        for item in db.scalars(query):
            stores.setdefault(item.igdb_id, []).append(store.board_out(item))
    return stores


def card_fields(card: BoardCard) -> dict[str, Any]:
    return {
        "notes": card.notes,
        "user_rating": card.user_rating,
        "finish_date": card.finish_date.isoformat() if card.finish_date else None,
        "target": card.target,
        "target_price_cents": card.target_price_cents,
        "hidden": card.hidden,
        "up_next_position": card.up_next_position,
    }


def card_state(db: Session, card: BoardCard) -> dict[str, Any]:
    price = deals.prices_by_card(db, card.profile_id, [card]).get(card.id)
    return {"id": card.id, **card_fields(card), "price": price}


def cards_out(db: Session, profile_id: int, cards: list[BoardCard]) -> list[dict[str, Any] | None]:
    card_game_ids = {card.igdb_id for card in cards}
    by_game = stores_by_game(db, profile_id, card_game_ids)
    dlc_by_parent: dict[int, list[int]] = {}
    if card_game_ids:
        for rel in db.scalars(
            select(GameRelationship).where(
                GameRelationship.kind == "dlc", GameRelationship.parent_igdb_id.in_(card_game_ids)
            )
        ):
            dlc_by_parent.setdefault(rel.parent_igdb_id, []).append(rel.child_igdb_id)
    dlc_ids = {child for children in dlc_by_parent.values() for child in children}
    dlc_games = (
        {
            g.igdb_id: g
            for g in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_(dlc_ids)).options(defer(IGDBGame.raw_data)))
        }
        if dlc_ids
        else {}
    )
    lists: dict[int, list[dict[str, Any]]] = {}
    for summary in completion_data.list_summaries(db, profile_id, card_game_ids, include_hidden=True):
        lists.setdefault(summary["igdb_id"], []).append(summary)
    prices = deals.prices_by_card(db, profile_id, cards)
    out: list[dict[str, Any] | None] = []
    for card in cards:
        game = card.game
        if not game:
            out.append(None)
            continue
        out.append(
            {
                "id": card.id,
                "igdb_id": game.igdb_id,
                "position": card.position,
                **card_fields(card),
                "price": prices.get(card.id),
                "game": game_summary(game),
                "stores": by_game.get(game.igdb_id, []),
                "platinum": any(s["kind"] for s in lists.get(game.igdb_id, [])),
                "no_achievements": any(s["no_achievements"] for s in lists.get(game.igdb_id, [])),
                "achievement_percent": max(
                    (
                        completion_data.percent_of(s)
                        for s in lists.get(game.igdb_id, [])
                        if completion_data.has_progress(s)
                    ),
                    default=None,
                ),
                "dlc": [game_summary(dlc_games[i]) for i in dlc_by_parent.get(game.igdb_id, []) if i in dlc_games],
            }
        )
    return out


def finish_cards(cards: list[BoardCard], target: BoardColumn, stamp: bool, today: date | None) -> list[int]:
    if target.name.strip().lower() not in progress_data.FINISHED_STATUSES:
        return []
    arriving = [card for card in cards if card.column_id != target.id]
    for card in arriving:
        card.added_by_sync = False
    if not stamp:
        return []
    stamped = [card for card in arriving if card.finish_date is None]
    for card in stamped:
        card.finish_date = upcoming_data.clamp_today(today)
    return [card.id for card in stamped]


UP_NEXT_LIMIT = 5


def up_next_out(db: Session, profile_id: int) -> dict[str, Any]:
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile_id, BoardCard.up_next_position.is_not(None), BoardCard.hidden.is_(False))
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        .order_by(BoardCard.up_next_position, BoardCard.id)
    ).all()
    return {"cards": [out for out in cards_out(db, profile_id, list(cards)) if out]}


def move_cards(
    db: Session, profile_id: int, cards: list[BoardCard], target: BoardColumn, stamp: bool, today: date | None
) -> tuple[list[dict[str, Any]], list[int]]:
    following: dict[int, int | None] = {}
    for column_id in {card.column_id for card in cards}:
        old_order = db.scalars(
            select(BoardCard.id)
            .where(BoardCard.profile_id == profile_id, BoardCard.column_id == column_id)
            .order_by(BoardCard.position, BoardCard.id)
        ).all()
        following.update(zip(old_order, [*old_order[1:], None]))
    previous = [
        {
            "card_id": card.id,
            "column_id": card.column_id,
            "position": card.position,
            "before_card_id": following.get(card.id),
        }
        for card in cards
    ]
    origins = {card.column_id for card in cards} - {target.id}
    moving = {card.id for card in cards}
    rest = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile_id, BoardCard.column_id == target.id, BoardCard.id.not_in(moving))
        .order_by(BoardCard.position, BoardCard.id)
    ).all()
    finish_date_set = finish_cards(cards, target, stamp, today)
    for card in cards:
        card.column_id = target.id
    for index, card in enumerate([*rest, *cards], 1):
        card.position = index * 1024
    db.flush()
    for origin_id in origins:
        reindex(db, profile_id, origin_id)
    db.flush()
    return previous, finish_date_set


def set_hidden(cards: list[BoardCard], hidden: bool) -> None:
    for card in cards:
        card.hidden = hidden
        if hidden:
            card.up_next_position = None


def update_card(card: BoardCard, changes: dict[str, Any]) -> None:
    for field, value in changes.items():
        if field == "notes" and value is None:
            value = ""
        setattr(card, field, value)
    if card.hidden:
        card.up_next_position = None


def set_up_next(db: Session, profile_id: int, ids: list[int]) -> None:
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    if len(ids) > UP_NEXT_LIMIT:
        raise HTTPException(400, f"Up Next holds at most {UP_NEXT_LIMIT} games")
    lock_library(db, profile_id)
    owned = {
        card.id: card
        for card in db.scalars(
            select(BoardCard).where(
                BoardCard.profile_id == profile_id, BoardCard.hidden.is_(False), BoardCard.id.in_(ids)
            )
        )
    }
    if len(owned) != len(ids):
        raise HTTPException(404, "Card not found")
    db.execute(
        update(BoardCard)
        .where(BoardCard.profile_id == profile_id, BoardCard.up_next_position.is_not(None))
        .values(up_next_position=None)
    )
    db.expire_all()
    for index, card_id in enumerate(ids, 1):
        owned[card_id].up_next_position = index


def search_igdb(db: Session, q: str) -> list[dict[str, Any]]:
    try:
        records = search_games(db, q.strip())
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc
    output = []
    for record in records:
        if not record.get("id") or not record.get("name"):
            continue
        cover = record.get("cover") or {}
        cover_url = https_url(cover.get("url") if isinstance(cover, dict) else None)
        output.append(
            {
                "igdb_id": int(record["id"]),
                "name": record["name"],
                "slug": record.get("slug"),
                "cover_url": cover_url,
                "aggregated_rating": record.get("aggregated_rating"),
                "release_date": release_date_of(record),
            }
        )
    return output


def add_game(
    db: Session, profile_id: int, igdb_id: int, column_id: int | None, restore: bool = False
) -> tuple[IGDBGame, BoardCard | None, BoardColumn | None]:
    try:
        game = add_game_by_id(db, igdb_id)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc
    if column_id is not None:
        column = db.get(BoardColumn, column_id)
        if not column or column.profile_id != profile_id:
            raise HTTPException(status_code=400, detail="Choose a valid board column")
    db.flush()
    lock_library(db, profile_id)
    card = ensure_card(db, profile_id, game, column_id, explicit=True, restore=restore)
    if card and not restore:
        card.added_by_sync = False
    column = db.get(BoardColumn, card.column_id) if card else None
    return game, card, column


def game_detail(db: Session, profile_id: int, igdb_id: int) -> dict[str, Any]:
    game = db.get(IGDBGame, igdb_id)
    if not game:
        raise HTTPException(404, "IGDB game not found; add it through IGDB search or ID first")
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == igdb_id))
    dlc_games = db.scalars(
        select(IGDBGame)
        .join(GameRelationship, GameRelationship.child_igdb_id == IGDBGame.igdb_id)
        .where(GameRelationship.parent_igdb_id == igdb_id, GameRelationship.kind == "dlc")
        .options(defer(IGDBGame.raw_data))
    ).all()
    return {
        "game": game_summary(game),
        "igdb_data": game.raw_data,
        "card": {**card_state(db, card), "column_id": card.column_id} if card else None,
        "stores": [
            store.board_out(item, detailed=True)
            for store in STORES
            for item in db.scalars(
                select(store.model).where(store.model.profile_id == profile_id, store.model.igdb_id == igdb_id)
            )
        ],
        "dlc": [game_summary(item) for item in dlc_games],
    }


def resolve_game(db: Session, payload: ManualMatch) -> IGDBGame:
    try:
        ref = payload.ref
        return add_game_by_id(db, ref) if isinstance(ref, int) else add_game_by_slug(db, ref)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc


def change_match(db: Session, profile_id: int, igdb_id: int, payload: ManualMatch) -> tuple[IGDBGame, BoardCard | None]:
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile_id, BoardCard.igdb_id == igdb_id))
    if card is None and not any(
        db.scalar(select(store.model).where(store.model.profile_id == profile_id, store.model.igdb_id == igdb_id))
        for store in STORES
    ):
        raise HTTPException(404, "Game not found in your library")
    game = resolve_game(db, payload)
    if is_dlc(game):
        raise HTTPException(400, "That IGDB entry is DLC or an expansion. Choose its main game.")
    db.flush()
    lock_library(db, profile_id)
    db.expire_all()
    new_card = rematch_game(db, profile_id, igdb_id, game)
    return game, new_card


def stats(db: Session, profile_id: int) -> dict[str, Any]:
    columns = columns_of(db, profile_id)
    cards = db.scalars(
        select(BoardCard)
        .where(visible_cards(profile_id))
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
    ).all()
    by_game = stores_by_game(db, profile_id)
    without_achievements = completion_data.no_achievement_games(db, profile_id)
    column_names = {c.id: c.name.strip().lower() for c in columns}
    counts: dict[int, int] = {}
    minutes = {store.label: 0 for store in STORES}
    store_games = {store.label: 0 for store in STORES}
    ratings = {star: 0 for star in range(1, 6)}
    by_year: dict[int, int] = {}
    finished = perfect = played = 0
    backlog_seconds = backlog_known = backlog_unknown = 0
    top: list[tuple[int, str, BoardCard, str | None]] = []
    for card in cards:
        counts[card.column_id] = counts.get(card.column_id, 0) + 1
        stores = by_game.get(card.igdb_id, [])
        total = 0
        for platform in {store["platform"] for store in stores}:
            store_games[platform] += 1
        for store in stores:
            value = store["playtime_forever"] or 0
            minutes[store["platform"]] += value
            total += value
        if total > 0:
            played += 1
            image = next((s["image_url"] for s in stores if s.get("image_url")), None)
            top.append((total, card.game.name, card, image))
        if card.finish_date or column_names.get(card.column_id) in progress_data.FINISHED_STATUSES:
            finished += 1
        if progress_data.in_backlog(card.finish_date, card.target, card.column_id, column_names):
            estimate = beat_seconds(card.game)
            if estimate:
                backlog_seconds += estimate
                backlog_known += 1
            else:
                backlog_unknown += 1
        if card.finish_date:
            by_year[card.finish_date.year] = by_year.get(card.finish_date.year, 0) + 1
        if any(s["perfect"] for s in stores) or card.igdb_id in without_achievements:
            perfect += 1
        if card.user_rating in ratings:
            ratings[card.user_rating] += 1
    rated = sum(ratings.values())
    top.sort(key=lambda row: (-row[0], row[1].lower()))
    return {
        "game_count": len(cards),
        "column_counts": [{"id": c.id, "name": c.name, "count": counts.get(c.id, 0)} for c in columns],
        "playtime": {
            "total_minutes": sum(minutes.values()),
            "steam_minutes": minutes["Steam"],
            "playstation_minutes": minutes["PlayStation"],
            "nintendo_minutes": minutes["Nintendo"],
            "xbox_minutes": minutes["Xbox"],
            "played_games": played,
        },
        "store_counts": {
            "steam": store_games["Steam"],
            "playstation": store_games["PlayStation"],
            "gog": store_games["GOG"],
            "nintendo": store_games["Nintendo"],
            "xbox": store_games["Xbox"],
        },
        "finished_count": finished,
        "backlog": {"hours": round(backlog_seconds / 3600, 1), "games": backlog_known, "unknown": backlog_unknown},
        "perfect_count": perfect,
        "ratings": {
            "average": round(sum(star * n for star, n in ratings.items()) / rated, 2) if rated else None,
            "rated": rated,
            "unrated": len(cards) - rated,
            "distribution": [{"stars": star, "count": n} for star, n in ratings.items()],
        },
        "finished_by_year": [{"year": year, "count": count} for year, count in sorted(by_year.items())],
        "achievements": achievement_data.stats_summary(db, profile_id),
        "top_played": [
            {
                "igdb_id": card.igdb_id,
                "name": name,
                "cover_url": https_url(card.game.cover_url) or image,
                "minutes": total,
            }
            for total, name, card, image in top[:10]
        ],
    }


def out_now_cards(db: Session, profile_id: int, today: date | None) -> list[dict[str, Any]]:
    ids = upcoming_data.out_now_card_ids(db, profile_id, today)
    cards = {
        card.id: card
        for card in db.scalars(
            select(BoardCard)
            .where(BoardCard.id.in_(ids))
            .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        )
    }
    return [out for out in cards_out(db, profile_id, [cards[i] for i in ids]) if out]


ON_SALE_LIMIT = 10


def on_sale_cards(db: Session, profile_id: int) -> list[dict[str, Any]]:
    cards = db.scalars(
        select(BoardCard)
        .join(BoardColumn, BoardColumn.id == BoardCard.column_id)
        .where(visible_cards(profile_id), func.lower(BoardColumn.name) == "wishlist")
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
    ).all()
    prices = deals.prices_by_card(db, profile_id, cards)
    on_sale = sorted(
        (card for card in cards if card.id in prices and prices[card.id]["on_sale"]),
        key=lambda card: (
            card.target_price_cents is None,
            -prices[card.id]["discount_pct"],
            card.game.name.casefold(),
            card.id,
        ),
    )
    return [out for out in cards_out(db, profile_id, on_sale[:ON_SALE_LIMIT]) if out]


def columns_of(db: Session, profile_id: int) -> list[BoardColumn]:
    return list(
        db.scalars(
            select(BoardColumn)
            .where(BoardColumn.profile_id == profile_id)
            .order_by(BoardColumn.position, BoardColumn.id)
        )
    )
