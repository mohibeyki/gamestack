"""Export one library as a versioned JSON document or a flat CSV.

Everything here is scoped to the given profile (library). Only library data is exported: never API keys, tokens,
encrypted credentials or account identifiers (a Steam app id, PlayStation title id or GOG product id
identifies a game, not an account). The CSV uses the columns `app.import_csv` reads (igdb_id, title, status).
"""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, defer, joinedload

from .achievements import export_by_item
from .models import (
    BoardCard,
    BoardColumn,
    GameRelationship,
    GOGLibraryItem,
    IGDBGame,
    NintendoLibraryItem,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
    XboxLibraryItem,
    iso_utc,
)
from .stores import STORES
from .util import https_url, split_list

EXPORT_FORMAT = "gamestack-export"
EXPORT_VERSION = 1

CSV_COLUMNS = [
    "igdb_id",
    "title",
    "status",
    "position",
    "rating",
    "finish_date",
    "hidden",
    "notes",
    "added",
    "release_date",
    "steam_app_id",
    "steam_playtime_minutes",
    "steam_achievements_earned",
    "steam_achievements_total",
    "psn_platforms",
    "psn_playtime_minutes",
    "psn_trophy_progress",
    "psn_platinum",
    "psn_plus",
    "gog_product_id",
]


def filename_for(display_name: str | None, extension: str, now: datetime | None = None) -> str:
    """gamestack-<account name>-<date>.<ext>, with the name reduced to safe ASCII (left out without one)."""
    safe = re.sub(r"[^a-z0-9]+", "-", (display_name or "").casefold().encode("ascii", "ignore").decode()).strip("-")
    stamp = (now or datetime.now(timezone.utc)).date().isoformat()
    return "-".join(part for part in ("gamestack", safe[:40].strip("-"), stamp) if part) + f".{extension}"


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return iso_utc(value)
    return value.isoformat() if value else None


def _game_fields(game: IGDBGame) -> dict[str, Any]:
    return {
        "title": game.name,
        "release_date": _iso(game.release_date),
        "cover_url": https_url(game.cover_url),
        "slug": game.slug,
    }


def _steam_out(item: SteamLibraryItem, achievements: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "app_id": item.app_id,
        "title": item.source_title,
        "playtime_minutes": item.playtime_forever,
        "last_played_at": _iso(item.last_played_at),
        "achievements_earned": item.achievements_earned,
        "achievements_total": item.achievements_total,
        "achievements": achievements,
    }


def _psn_out(item: PSNLibraryItem, trophies: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "title_id": item.title_id,
        "title": item.source_title,
        "platforms": split_list(item.platforms),
        "playtime_minutes": item.playtime_forever,
        "last_played_at": _iso(item.last_played_at),
        "trophy_progress": item.trophy_progress,
        "platinum": bool(item.platinum),
        "ps_plus": bool(item.ps_plus),
        "trophies": trophies,
    }


def _gog_out(item: GOGLibraryItem, _achievements: list[dict[str, Any]]) -> dict[str, Any]:
    return {"product_id": item.product_id, "title": item.source_title}


# How each store appears in a game of the export: its key in the JSON and how an item is written.
def _nintendo_out(item: NintendoLibraryItem, _achievements: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "title_id": item.title_id,
        "title": item.source_title,
        "playtime_minutes": item.playtime_forever,
        "last_played_at": _iso(item.last_played_at),
    }


def _xbox_out(item: XboxLibraryItem, achievements: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "title_id": item.title_id,
        "title": item.source_title,
        "playtime_minutes": item.playtime_forever,
        "last_played_at": _iso(item.last_played_at),
        "achievements_earned": item.achievements_earned,
        "achievements_total": item.achievements_total,
        "achievements": achievements,
    }


_EXPORTED = {
    "steam": ("steam", _steam_out),
    "psn": ("playstation", _psn_out),
    "gog": ("gog", _gog_out),
    "nintendo": ("nintendo", _nintendo_out),
    "xbox": ("xbox", _xbox_out),
}


def build_export(db: Session, profile: Profile) -> dict[str, Any]:
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position, BoardColumn.id)
    ).all()
    names = {c.id: c.name for c in columns}
    order = {c.id: i for i, c in enumerate(columns)}
    cards = sorted(
        db.scalars(
            select(BoardCard)
            .where(BoardCard.profile_id == profile.id)
            .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        ),
        key=lambda c: (order.get(c.column_id, len(order)), c.position, c.id),
    )
    detail = export_by_item(db, profile.id)
    exported: dict[str, dict[int, list[dict[str, Any]]]] = {}
    for store in STORES:
        key_column = getattr(store.model, store.key)
        grouped = exported[store.name] = {}
        write = _EXPORTED[store.name][1]
        for item in db.scalars(
            select(store.model)
            .where(store.model.profile_id == profile.id, store.model.igdb_id.is_not(None))
            .order_by(key_column)
        ):
            key = getattr(item, store.key)
            grouped.setdefault(item.igdb_id, []).append(write(item, detail.get((store.name, key), [])))
    game_ids = {c.igdb_id for c in cards}
    dlc: dict[int, list[dict[str, Any]]] = {}
    if game_ids:
        rows = db.execute(
            select(GameRelationship.parent_igdb_id, IGDBGame)
            .join(IGDBGame, IGDBGame.igdb_id == GameRelationship.child_igdb_id)
            .where(GameRelationship.kind == "dlc", GameRelationship.parent_igdb_id.in_(game_ids))
            .options(defer(IGDBGame.raw_data))
            .order_by(IGDBGame.name, IGDBGame.igdb_id)
        )
        for parent_id, child in rows:
            dlc.setdefault(parent_id, []).append({"igdb_id": child.igdb_id, **_game_fields(child)})
    games = [
        {
            "igdb_id": card.igdb_id,
            **_game_fields(card.game),
            "status": names.get(card.column_id),
            "position": card.position,
            "rating": card.user_rating,
            "finish_date": _iso(card.finish_date),
            "target": card.target,
            "hidden": card.hidden,
            "notes": card.notes,
            "added": _iso(card.created_at),
            **{_EXPORTED[name][0]: exported[name].get(card.igdb_id, []) for name in exported},
            "dlc": dlc.get(card.igdb_id, []),
        }
        for card in cards
    ]
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "goals": {
            "finished_per_year": profile.goal_finished_per_year,
            "platinums_per_year": profile.goal_platinums_per_year,
        },
        "statuses": [{"name": c.name, "position": i + 1} for i, c in enumerate(columns)],
        "games": games,
    }


def _text(value: str | None) -> str:
    """Neutralise spreadsheet formulas in user-controlled text (a leading = + - @ would be evaluated)."""
    value = value or ""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def _sum(items: list[dict[str, Any]], key: str) -> int | str:
    values = [i[key] for i in items if i[key] is not None]
    return sum(values) if values else ""


def export_csv(document: dict[str, Any]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, lineterminator="\r\n")
    writer.writeheader()
    for game in document["games"]:
        steam, psn = game["steam"], game["playstation"]
        writer.writerow(
            {
                "igdb_id": game["igdb_id"],
                "title": _text(game["title"]),
                "status": _text(game["status"]),
                "position": game["position"],
                "rating": game["rating"] if game["rating"] is not None else "",
                "finish_date": game["finish_date"] or "",
                "hidden": "true" if game["hidden"] else "",
                "notes": _text(game["notes"]),
                "added": game["added"] or "",
                "release_date": game["release_date"] or "",
                "steam_app_id": "|".join(s["app_id"] for s in steam),
                "steam_playtime_minutes": _sum(steam, "playtime_minutes"),
                "steam_achievements_earned": _sum(steam, "achievements_earned"),
                "steam_achievements_total": _sum(steam, "achievements_total"),
                "psn_platforms": "|".join(dict.fromkeys(p for item in psn for p in item["platforms"])),
                "psn_playtime_minutes": _sum(psn, "playtime_minutes"),
                "psn_trophy_progress": max(
                    (i["trophy_progress"] for i in psn if i["trophy_progress"] is not None), default=""
                ),
                "psn_platinum": "true" if any(i["platinum"] for i in psn) else "",
                "psn_plus": "true" if any(i["ps_plus"] for i in psn) else "",
                "gog_product_id": "|".join(g["product_id"] for g in game.get("gog", [])),
            }
        )
    return out.getvalue()
