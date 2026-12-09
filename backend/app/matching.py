"""Matching a store item's title to an IGDB game: cleaning titles up, exact-name lookups and suggestions."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .board import ensure_card, link_item
from .igdb import IGDBError, add_game_by_id, games_for_store_ids, search_games
from .models import IGDBGame
from .runs import Phase, StepContext, among, keyset_order, keyset_phase, planned_phase, progress_stage, progress_step
from .util import from_timestamp, https_url


def normalized_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", title.casefold())


_SYMBOLS = re.compile(r"[™®©]")
_PLATFORM_TAG = re.compile(r"\s*(?:[-–—:]\s*)?\(?\s*PS[45](?:\s*(?:&|and|/|,|\+)\s*PS[45])*\s*\)?\s*$", re.IGNORECASE)
_EDITION = re.compile(
    r"\s*(?:[-–—:]\s*)?\(?(?:standard|digital|deluxe|digital deluxe|ultimate|complete|gold|premium|definitive|"
    r"game of the year|goty|launch|special|collector'?s|anniversary|enhanced|ps[45])\s+edition\)?\s*$",
    re.IGNORECASE,
)


def clean_title(title: str) -> str:
    """Drop trademark symbols and trailing platform tags so the title can be compared with IGDB's."""
    text = " ".join(_SYMBOLS.sub("", title or "").split())
    while True:
        stripped = _PLATFORM_TAG.sub("", text).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    return text or " ".join(_SYMBOLS.sub("", title or "").split())


def title_variants(title: str) -> list[str]:
    """The cleaned title, then the same without a trailing edition name ("... Deluxe Edition")."""
    cleaned = clean_title(title)
    variants = [cleaned]
    stripped = _EDITION.sub("", cleaned).strip()
    if stripped and stripped != cleaned:
        variants.append(stripped)
    return variants


def match_exact_title(db: Session, title: str) -> IGDBGame | None:
    """The single IGDB game whose normalized name equals the title's, or None when there are none or several."""
    if not title:
        return None
    results = search_games(db, title, limit=10)
    wanted = normalized_title(title)
    exact = [item for item in results if item.get("id") and normalized_title(str(item.get("name", ""))) == wanted]
    unique = {int(item["id"]): item for item in exact}
    if len(unique) != 1:
        return None
    return add_game_by_id(db, next(iter(unique)))


def _names(record: dict[str, Any]) -> set[str]:
    names = {normalized_title(str(record.get("name") or ""))}
    for alt in record.get("alternative_names") or []:
        if isinstance(alt, dict) and alt.get("name"):
            names.add(normalized_title(str(alt["name"])))
    return names - {""}


def match_by_title(db: Session, title: str, platforms: list[int] | None = None) -> tuple[IGDBGame | None, str]:
    """(game, method) for the title and then for the title without an edition suffix; only a single exact hit counts.

    With `platforms` (IGDB platform ids), a search limited to them that also looks at alternative names comes first
    (method "platform_search"); an exact search on the whole catalog follows (method "exact_title")."""
    for variant in title_variants(title):
        wanted = normalized_title(variant)
        if not wanted:
            continue
        if platforms:
            results = search_games(db, variant, limit=10, platforms=platforms, with_alternative_names=True)
            hits = {int(r["id"]) for r in results if r.get("id") and wanted in _names(r)}
            if len(hits) == 1:
                return add_game_by_id(db, next(iter(hits))), "platform_search"
        game = match_exact_title(db, variant)
        if game:
            return game, "exact_title"
    return None, ""


def match_rows(
    db: Session,
    profile_id: int,
    rows: list[Any],
    counts: dict[str, int],
    platforms: Callable[[Any], list[int]],
    default_column: Callable[[Any], str],
) -> None:
    """Match each unmatched game row by title, link it and give it a card. A failed IGDB lookup is counted and the
    row stays for the next sync."""
    pending = [row for row in rows if row.igdb_id is None and row.app_type != "other"]
    progress_stage("Matching titles", len(pending))
    for number, row in enumerate(pending):
        progress_step(number)
        try:
            game, method = match_by_title(db, row.source_title, platforms(row))
        except IGDBError:
            counts["igdb_lookup_errors"] += 1
            continue
        if game:
            link_item(db, row, game, method)
            ensure_card(db, profile_id, game, default_column=default_column(row), promote_wishlist=True)
            counts["matched_by_platform_search" if method == "platform_search" else "matched_by_title"] += 1
            db.commit()


def _unmatched_present(ctx: StepContext, model: Any, key: str, where: tuple[Any, ...] = ()) -> list[Any]:
    """Filter for the game rows of this sync (`data["present"]` holds their keys) that have no match yet."""
    return [
        model.igdb_id.is_(None),
        model.app_type != "other",
        among(getattr(model, key), ctx.data["present"]),
        *where,
    ]


def _link_match(ctx: StepContext, row: Any, game: IGDBGame, method: str, default_column: str) -> None:
    link_item(ctx.db, row, game, method)
    ensure_card(ctx.db, ctx.profile_id, game, default_column=default_column, promote_wishlist=True)
    ctx.db.commit()


def match_ids_phase(
    model: Any, key: str, source: int, method: str, count_key: str, default_column: Callable[[Any], str]
) -> Phase:
    """Match the unmatched game rows of this sync by their store id (`source` is the IGDB external-game source).
    One lookup plans the matches; the links are made one by one. A failed lookup is counted in `igdb_lookup_errors`."""

    def plan(ctx: StepContext) -> list[Any]:
        column = getattr(model, key)
        keys = ctx.db.scalars(
            select(column)
            .where(model.profile_id == ctx.profile_id, *_unmatched_present(ctx, model, key))
            .order_by(keyset_order(column))
        ).all()
        try:
            games = games_for_store_ids(ctx.db, list(keys), source)
        except IGDBError:
            ctx.counts["igdb_lookup_errors"] += 1
            return []
        return sorted([item_key, game.igdb_id] for item_key, game in games.items())

    def link(ctx: StepContext, planned: list[Any]) -> None:
        item_key, igdb_id = planned
        row = ctx.db.scalar(select(model).where(model.profile_id == ctx.profile_id, getattr(model, key) == item_key))
        game = ctx.db.get(IGDBGame, igdb_id)
        if row is not None and game is not None and row.igdb_id is None:
            _link_match(ctx, row, game, method, default_column(row))
            ctx.counts[count_key] += 1

    return planned_phase("match_ids", "Matching games by store id", plan, link)


def match_titles_phase(
    model: Any,
    key: str,
    default_column: Callable[[Any], str],
    platforms: Callable[[Any], list[int]] | None = None,
    where: tuple[Any, ...] = (),
) -> Phase:
    """Match the unmatched game rows of this sync by title, in key order, 50 rows per query. `platforms(row)` limits
    the search to IGDB platforms; `where` narrows the rows. A failed lookup is counted in `igdb_lookup_errors` and the
    row stays for the next sync."""

    def match(ctx: StepContext, row: Any) -> None:
        try:
            game, method = match_by_title(ctx.db, row.source_title, platforms(row) if platforms else None)
        except IGDBError:
            ctx.counts["igdb_lookup_errors"] += 1
            return
        if game:
            _link_match(ctx, row, game, method, default_column(row))
            ctx.counts["matched_by_platform_search" if method == "platform_search" else "matched_by_title"] += 1

    return keyset_phase(
        "match_titles",
        "Matching titles",
        model,
        key,
        lambda ctx: _unmatched_present(ctx, model, key, where),
        match,
    )


def suggestions(db: Session, title: str, platforms: list[int] | None = None, limit: int = 6) -> list[dict[str, Any]]:
    """IGDB candidates for manual matching, exact name matches first. Not saved to the catalog."""
    variant = title_variants(title)[0]
    results = search_games(db, variant, limit=12, platforms=platforms, with_alternative_names=True) if platforms else []
    if not results:
        results = search_games(db, variant, limit=12, with_alternative_names=True)
    wanted = normalized_title(variant)
    results = sorted(results, key=lambda r: wanted not in _names(r))
    out: list[dict[str, Any]] = []
    seen: set[int] = set()
    for record in results:
        if not record.get("id") or not record.get("name") or int(record["id"]) in seen:
            continue
        seen.add(int(record["id"]))
        cover = record.get("cover") if isinstance(record.get("cover"), dict) else {}
        released = from_timestamp(record.get("first_release_date"))
        out.append(
            {
                "igdb_id": int(record["id"]),
                "name": str(record["name"]),
                "slug": record.get("slug"),
                "cover_url": https_url(cover.get("url")),
                "aggregated_rating": record.get("aggregated_rating"),
                "release_date": released.date().isoformat() if released else None,
            }
        )
        if len(out) == limit:
            break
    return out
