from __future__ import annotations

import json
import logging
import time
from collections.abc import Collection
from datetime import datetime, timedelta
from itertools import batched
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from . import igdb
from .config import get_settings
from .models import BoardCard, BoardColumn, SteamPrice, SteamWishlistItem, aware, iso_utc, utcnow
from .util import from_timestamp

logger = logging.getLogger(__name__)

BATCH_SIZE = 50
REQUEST_TIMEOUT_SECONDS = 15
APP_LOOKUP_RETRY_DAYS = 30
LOWEST_SEEN_AFTER_DAYS = 30
STORE_PAGE = "https://store.steampowered.com/app/{}/"


def refresh(db: Session, deadline: float) -> dict[str, int]:
    rows = _tracked_rows(db)
    _find_app_ids(db, rows, deadline)
    priced = [row for row in rows.values() if row.app_id]
    priced.sort(key=lambda row: (row.checked_at is not None, aware(row.checked_at) or utcnow(), row.igdb_id))
    counts = {"games": len(priced), "updated": 0, "failed_batches": 0}
    for batch in batched([row.igdb_id for row in priced], BATCH_SIZE):
        if time.monotonic() >= deadline:
            logger.warning("Steam price check stopped at its time limit")
            break
        try:
            counts["updated"] += _check_batch(db, [rows[igdb_id] for igdb_id in batch])
        except (httpx.HTTPError, ValueError, SQLAlchemyError) as exc:
            db.rollback()
            counts["failed_batches"] += 1
            logger.warning("Steam price check failed for one batch: %s", exc)
    return counts


def _tracked_rows(db: Session) -> dict[int, SteamPrice]:
    wishlisted = set(
        db.scalars(
            select(BoardCard.igdb_id)
            .join(BoardColumn, BoardColumn.id == BoardCard.column_id)
            .where(BoardCard.hidden.is_(False), func.lower(BoardColumn.name) == "wishlist")
        )
    )
    from_wishlists: dict[int, str] = {}
    for igdb_id, app_id in db.execute(
        select(SteamWishlistItem.igdb_id, SteamWishlistItem.app_id).where(SteamWishlistItem.igdb_id.in_(wishlisted))
    ):
        from_wishlists[igdb_id] = min(app_id, from_wishlists.get(igdb_id, app_id), key=_app_order)
    rows = {row.igdb_id: row for row in db.scalars(select(SteamPrice).where(SteamPrice.igdb_id.in_(wishlisted)))}
    country = get_settings().store_country
    for igdb_id in wishlisted:
        row = rows.get(igdb_id)
        if row is None:
            row = rows[igdb_id] = SteamPrice(igdb_id=igdb_id, country=country)
        app_id = from_wishlists.get(igdb_id)
        if app_id and app_id != row.app_id:
            _forget_price(row)
            row.app_id = app_id
            db.add(row)
    db.commit()
    return rows


def _app_order(app_id: str) -> tuple[int, str]:
    return len(app_id), app_id


def _find_app_ids(db: Session, rows: dict[int, SteamPrice], deadline: float) -> None:
    retry_before = utcnow() - timedelta(days=APP_LOOKUP_RETRY_DAYS)
    unknown = sorted(
        igdb_id
        for igdb_id, row in rows.items()
        if not row.app_id and (row.checked_at is None or aware(row.checked_at) < retry_before)
    )
    for batch in batched(unknown, igdb.EXTERNAL_BATCH_SIZE):
        if time.monotonic() >= deadline:
            return
        try:
            found = igdb.store_ids_for_games(db, list(batch), igdb.EXTERNAL_STEAM)
            for igdb_id in batch:
                app_ids = [uid for uid in found.get(igdb_id, ()) if uid.isdecimal()]
                row = rows[igdb_id]
                row.app_id = min(app_ids, key=_app_order, default=None)
                row.checked_at = None if row.app_id else utcnow()
                db.add(row)
            db.commit()
        except (igdb.IGDBError, SQLAlchemyError) as exc:
            db.rollback()
            logger.warning("Steam app id lookup failed for one batch: %s", exc)


def _check_batch(db: Session, rows: list[SteamPrice]) -> int:
    country = get_settings().store_country
    answers = fetch_prices([int(row.app_id) for row in rows], country)
    now = utcnow()
    updated = 0
    for row in rows:
        price = answers.get(row.app_id)
        if price is None:
            row.checked_at = now
            continue
        _store_price(row, price, country, now)
        updated += 1
    db.commit()
    return updated


def fetch_prices(app_ids: list[int], country: str) -> dict[str, dict[str, Any]]:
    query = {
        "ids": [{"appid": app_id} for app_id in app_ids],
        "context": {"language": "english", "country_code": country},
        "data_request": {"include_release": True},
    }
    response = httpx.get(
        f"{get_settings().steam_api_url}/IStoreBrowseService/GetItems/v1/",
        params={"input_json": json.dumps(query, separators=(",", ":"))},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code != 200:
        raise ValueError(f"Steam store returned HTTP {response.status_code}")
    body = response.json()
    answer = body.get("response") if isinstance(body, dict) else None
    items = answer.get("store_items") if isinstance(answer, dict) else None
    if not isinstance(items, list):
        raise ValueError("Steam store returned an unexpected response")
    prices = {}
    for item in items:
        if isinstance(item, dict) and item.get("success") == 1 and (price := _parse_price(item)):
            prices[str(item.get("appid"))] = price
    return prices


def _parse_price(item: dict[str, Any]) -> dict[str, Any] | None:
    if item.get("is_free") is True:
        return {"final_cents": 0, "formatted_final": "Free"}
    option = item.get("best_purchase_option")
    if not isinstance(option, dict):
        return None
    final = _cents(option.get("final_price_in_cents"))
    formatted = _text(option.get("formatted_final_price"))
    if final is None or formatted is None:
        return None
    discounts = option.get("active_discounts")
    ends = [
        moment
        for discount in (discounts if isinstance(discounts, list) else [])
        if isinstance(discount, dict) and (moment := from_timestamp(discount.get("discount_end_date")))
    ]
    pct = option.get("discount_pct")
    return {
        "final_cents": final,
        "formatted_final": formatted,
        "original_cents": _cents(option.get("original_price_in_cents")),
        "formatted_original": _text(option.get("formatted_original_price")),
        "discount_pct": pct if isinstance(pct, int) and 0 < pct <= 100 else 0,
        "discount_ends_at": min(ends, default=None),
    }


def _cents(value: Any) -> int | None:
    text = str(value)
    return int(text) if text.isdecimal() and len(text) <= 9 else None


def _text(value: Any) -> str | None:
    return value[:40] if isinstance(value, str) and value else None


def _forget_price(row: SteamPrice) -> None:
    row.final_cents = row.original_cents = row.lowest_cents = None
    row.formatted_final = row.formatted_original = None
    row.discount_pct = 0
    row.discount_ends_at = row.lowest_at = row.tracked_since = row.checked_at = None


def _store_price(row: SteamPrice, price: dict[str, Any], country: str, now: datetime) -> None:
    if row.country != country:
        _forget_price(row)
        row.country = country
    row.original_cents = row.formatted_original = row.discount_ends_at = None
    row.discount_pct = 0
    for field, value in price.items():
        setattr(row, field, value)
    row.checked_at = now
    row.tracked_since = row.tracked_since or now
    if row.lowest_cents is None or row.final_cents < row.lowest_cents:
        row.lowest_cents, row.lowest_at = row.final_cents, now


def _price_out(row: SteamPrice, target_cents: int | None, now: datetime) -> dict[str, Any] | None:
    final, formatted, original = row.final_cents, row.formatted_final, row.formatted_original
    pct, ends_at = row.discount_pct, aware(row.discount_ends_at)
    if pct and ends_at and ends_at <= now:
        final, formatted, pct, ends_at = row.original_cents, row.formatted_original, 0, None
    if final is None or formatted is None:
        return None
    within_target = target_cents is None or final <= target_cents
    return {
        "final": formatted,
        "original": original if pct else None,
        "discount_pct": pct,
        "ends_at": iso_utc(ends_at) if pct else None,
        "on_sale": within_target and (pct > 0 or target_cents is not None),
        "lowest_seen": final <= row.lowest_cents
        and now - aware(row.tracked_since) >= timedelta(days=LOWEST_SEEN_AFTER_DAYS),
        "url": STORE_PAGE.format(row.app_id),
    }


def prices_by_card(db: Session, profile_id: int, cards: Collection[BoardCard]) -> dict[int, dict[str, Any]]:
    if not cards:
        return {}
    wishlist = set(
        db.scalars(
            select(BoardColumn.id).where(
                BoardColumn.profile_id == profile_id, func.lower(BoardColumn.name) == "wishlist"
            )
        )
    )
    wanted = [card for card in cards if card.column_id in wishlist]
    if not wanted:
        return {}
    rows = {
        row.igdb_id: row
        for row in db.scalars(
            select(SteamPrice).where(
                SteamPrice.igdb_id.in_([card.igdb_id for card in wanted]),
                SteamPrice.country == get_settings().store_country,
                SteamPrice.final_cents.is_not(None),
            )
        )
    }
    now = utcnow()
    return {
        card.id: price
        for card in wanted
        if (row := rows.get(card.igdb_id)) and (price := _price_out(row, card.target_price_cents, now))
    }
