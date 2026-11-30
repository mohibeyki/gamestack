"""The stores a library can be synced from, described once. Endpoints, syncs, export and stats loop over STORES
instead of repeating one block per store."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from . import gog, nintendo, psn, steam, xbox
from .models import GOGLibraryItem, NintendoLibraryItem, PSNLibraryItem, SteamLibraryItem, XboxLibraryItem, iso_utc
from .runs import unmatched_games
from .util import https_url, split_list


@dataclass(frozen=True)
class Store:
    name: str  # the platform in the API and in SyncRun
    label: str  # shown to people; also the "platform" of a store entry on a card
    model: type
    key: str  # the column holding the store's own id of an item
    run_sync: Callable[[Session, int], None]
    unmatched: Callable[[], Any]  # SQL filter for the items listed as unmatched games
    item_out: Callable[[Any], dict[str, Any]]
    unmatched_out: Callable[[Any], dict[str, Any]]
    board_out: Callable[..., dict[str, Any]]  # the item as a store entry of a game card
    not_configured: str  # the answer when a sync is started before connecting
    needs_raw: bool = False  # board_out reads raw_data

    @property
    def item_label(self) -> str:
        return f"{self.label} library item"


# ---------------------------------------------------------------------------------------------------
# Steam


def _steam_item_out(row: SteamLibraryItem) -> dict[str, Any]:
    return {
        "app_id": row.app_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "playtime_forever": row.playtime_forever,
        "last_played_at": iso_utc(row.last_played_at),
        "achievements_earned": row.achievements_earned,
        "achievements_total": row.achievements_total,
    }


def _steam_unmatched_out(row: SteamLibraryItem) -> dict[str, Any]:
    return {
        "app_id": row.app_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "playtime_forever": row.playtime_forever,
    }


def _achievement_progress(item: SteamLibraryItem | XboxLibraryItem) -> dict[str, Any]:
    """The cover's progress figure from the item's achievement counts (the same fields as PlayStation trophies)."""
    out: dict[str, Any] = {"trophy_progress": None, "perfect": False}
    if item.achievements_total:
        earned = item.achievements_earned or 0
        out["trophy_progress"] = min(earned * 100 // item.achievements_total, 100)
        out["perfect"] = earned >= item.achievements_total
    return out


def _steam_board_out(item: SteamLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    out = {
        "platform": "Steam",
        "app_id": item.app_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": iso_utc(item.last_played_at),
        "platinum": False,
        "achievements_earned": item.achievements_earned,
        "achievements_total": item.achievements_total,
        "last_trophy_at": iso_utc(item.last_achievement_at),
        **_achievement_progress(item),
    }
    if detailed:
        out["playtime_2weeks"] = item.playtime_2weeks
    return out


# ---------------------------------------------------------------------------------------------------
# PlayStation


def _psn_sources(item: PSNLibraryItem) -> list[str]:
    return split_list(item.sources) or ["played"]


def _psn_owned(item: PSNLibraryItem) -> bool:
    """Bought, per the purchased list or the played list's "how it was obtained" field."""
    return "purchased" in _psn_sources(item) or bool((item.raw_data or {}).get("owned"))


def _psn_board_out(item: PSNLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    return {
        "platform": "PlayStation",
        "app_id": item.title_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": iso_utc(item.last_played_at),
        "platforms": split_list(item.platforms),
        "image_url": https_url(item.image_url),
        "trophy_progress": item.trophy_progress,
        "platinum": bool(item.platinum),
        "perfect": psn.is_perfect(item.platinum, item.trophy_progress),
        "ps_plus": bool(item.ps_plus),
        "owned": _psn_owned(item),
        "last_trophy_at": iso_utc(item.last_trophy_at),
    }


def _psn_item_out(row: PSNLibraryItem) -> dict[str, Any]:
    return {
        "title_id": row.title_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "platforms": split_list(row.platforms),
        "playtime_forever": row.playtime_forever,
        "last_played_at": iso_utc(row.last_played_at),
        "sources": _psn_sources(row),
        "owned": _psn_owned(row),
        "ps_plus": bool(row.ps_plus),
        "image_url": https_url(row.image_url),
        "trophy_progress": row.trophy_progress,
        "platinum": bool(row.platinum),
    }


_PSN_UNMATCHED_KEYS = (
    "title_id",
    "title",
    "app_type",
    "platforms",
    "playtime_forever",
    "sources",
    "ps_plus",
    "image_url",
    "trophy_progress",
    "platinum",
)


def _psn_unmatched_out(row: PSNLibraryItem) -> dict[str, Any]:
    return {k: v for k, v in _psn_item_out(row).items() if k in _PSN_UNMATCHED_KEYS}


# ---------------------------------------------------------------------------------------------------
# GOG


def _gog_item_out(row: GOGLibraryItem) -> dict[str, Any]:
    return {
        "product_id": row.product_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "image_url": https_url(row.image_url),
    }


def _gog_board_out(item: GOGLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    # No playtime or progress: the same keys as the other stores so covers and stats treat it alike.
    return {
        "platform": "GOG",
        "app_id": item.product_id,
        "title": item.source_title,
        "playtime_forever": None,
        "last_played_at": None,
        "image_url": https_url(item.image_url),
        "trophy_progress": None,
        "platinum": False,
        "perfect": False,
    }


# ---------------------------------------------------------------------------------------------------
# Nintendo


def _nintendo_item_out(row: NintendoLibraryItem) -> dict[str, Any]:
    return {
        "title_id": row.title_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "playtime_forever": row.playtime_forever,
        "first_played_at": iso_utc(row.first_played_at),
        "last_played_at": iso_utc(row.last_played_at),
        "image_url": https_url(row.image_url),
    }


def _nintendo_board_out(item: NintendoLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    return {
        "platform": "Nintendo",
        "app_id": item.title_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": iso_utc(item.last_played_at),
        "image_url": https_url(item.image_url),
        "trophy_progress": None,
        "platinum": False,
        "perfect": False,
    }


# ---------------------------------------------------------------------------------------------------
# Xbox


def _xbox_item_out(row: XboxLibraryItem) -> dict[str, Any]:
    return {
        "title_id": row.title_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "playtime_forever": row.playtime_forever,
        "last_played_at": iso_utc(row.last_played_at),
        "image_url": https_url(row.image_url),
        "achievements_earned": row.achievements_earned,
        "achievements_total": row.achievements_total,
    }


def _xbox_board_out(item: XboxLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    return {
        "platform": "Xbox",
        "app_id": item.title_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": iso_utc(item.last_played_at),
        "image_url": https_url(item.image_url),
        "platinum": False,
        "achievements_earned": item.achievements_earned,
        "achievements_total": item.achievements_total,
        "last_trophy_at": iso_utc(item.last_achievement_at),
        **_achievement_progress(item),
    }


# In the order the stores are listed in the UI.
STORES = (
    Store(
        "steam",
        "Steam",
        SteamLibraryItem,
        "app_id",
        steam.run_sync,
        lambda: unmatched_games(SteamLibraryItem),
        _steam_item_out,
        _steam_unmatched_out,
        _steam_board_out,
        "Link Steam on the Account page before syncing",
    ),
    Store(
        "psn",
        "PlayStation",
        PSNLibraryItem,
        "title_id",
        psn.run_sync,
        psn.listed_unmatched,
        _psn_item_out,
        _psn_unmatched_out,
        _psn_board_out,
        "Connect PlayStation in the Sync tab before syncing",
        needs_raw=True,
    ),
    Store(
        "gog",
        "GOG",
        GOGLibraryItem,
        "product_id",
        gog.run_sync,
        lambda: unmatched_games(GOGLibraryItem),
        _gog_item_out,
        _gog_item_out,
        _gog_board_out,
        "Connect GOG in the Sync tab before syncing",
    ),
    Store(
        "nintendo",
        "Nintendo",
        NintendoLibraryItem,
        "title_id",
        nintendo.run_sync,
        lambda: unmatched_games(NintendoLibraryItem),
        _nintendo_item_out,
        _nintendo_item_out,
        _nintendo_board_out,
        "Connect Nintendo in the Sync tab before syncing",
    ),
    Store(
        "xbox",
        "Xbox",
        XboxLibraryItem,
        "title_id",
        xbox.run_sync,
        lambda: unmatched_games(XboxLibraryItem),
        _xbox_item_out,
        _xbox_item_out,
        _xbox_board_out,
        "Link Xbox on the Account page before syncing",
    ),
)
STORES_BY_NAME = {store.name: store for store in STORES}
