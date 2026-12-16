"""Upcoming releases from IGDB: anticipated main games that came out in the last two weeks or are still to come, in
fixed groups, for the profile's platforms (taken from its connected stores unless the caller chooses).

IGDB can know a release as an exact day, a month, a quarter or just a year (its `release_dates[].date_format`:
0 day, 1 month, 2 year, 3-6 Q1-Q4, 7 to be determined). The date shown for a game is the earliest one on the
chosen platforms, with the precision of that entry. The IGDB answer is cached for a few hours (see igdb.py).
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import igdb
from .models import BoardCard, BoardColumn, IGDBGame, excluded_igdb_ids, utcnow
from .stores import STORES
from .util import from_timestamp, https_url

OUT_NOW_DAYS = 14
YEARS_AHEAD = 2  # also the year after next: IGDB lists announced games that far ahead
TBD_FORMAT = 7
# date_format -> (precision, quarter)
FORMATS: dict[int, tuple[str, int | None]] = {
    0: ("day", None),
    1: ("month", None),
    2: ("year", None),
    3: ("quarter", 1),
    4: ("quarter", 2),
    5: ("quarter", 3),
    6: ("quarter", 4),
}
GROUPS = (
    ("out-now", "Out now"),
    ("this-month", "This month"),
    ("next-3-months", "Next 3 months"),
    ("later-this-year", "Later this year"),
    ("next-year-and-later", "Next year and later"),
    ("tba", "TBA"),
)


@dataclass(frozen=True)
class Platform:
    key: str
    label: str  # short, also what a game lists
    igdb_ids: tuple[int, ...]


PLATFORMS = (
    Platform("pc", "PC", (igdb.XBOX_PLATFORM_IDS["PC"],)),
    Platform("ps5", "PS5", (igdb.PLATFORM_IDS["PS5"],)),
    Platform("ps4", "PS4", (igdb.PLATFORM_IDS["PS4"],)),
    Platform("xbox-series", "Xbox X|S", (igdb.XBOX_PLATFORM_IDS["XboxSeries"],)),
    Platform("xbox-one", "Xbox One", (igdb.XBOX_PLATFORM_IDS["XboxOne"],)),
    Platform("switch", "Switch", (igdb.SWITCH_PLATFORM_IDS[0],)),
    Platform("switch-2", "Switch 2", (igdb.SWITCH_PLATFORM_IDS[1],)),
)
PLATFORMS_BY_KEY = {platform.key: platform for platform in PLATFORMS}
STORE_PLATFORMS = {
    "steam": ("pc",),
    "gog": ("pc",),
    "psn": ("ps5", "ps4"),
    "xbox": ("xbox-series", "xbox-one"),
    "nintendo": ("switch", "switch-2"),
}
ALL_PLATFORM_KEYS = [platform.key for platform in PLATFORMS]


def today() -> date:
    return utcnow().date()


def clamp_today(requested: date | None) -> date:
    """The client's local date when given, kept within a day of UTC today (the furthest apart any time zones are)."""
    utc = today()
    if requested is None:
        return utc
    return max(utc - timedelta(days=1), min(utc + timedelta(days=1), requested))


def parse_platform_keys(text: str | None) -> list[str] | None:
    """The platform keys of a comma-separated list; None when nothing is chosen. Raises ValueError on an unknown key."""
    keys = [key.strip() for key in (text or "").split(",") if key.strip()]
    unknown = [key for key in keys if key not in PLATFORMS_BY_KEY]
    if unknown:
        raise ValueError(f"Unknown platform: {', '.join(unknown)}. Use: {', '.join(ALL_PLATFORM_KEYS)}")
    return [key for key in ALL_PLATFORM_KEYS if key in keys] or None


def store_platform_keys(db: Session, profile_id: int) -> list[str]:
    """The platforms of the stores that have items in the profile's library; empty without any store."""
    connected = {
        key
        for store in STORES
        if db.scalar(select(store.model).where(store.model.profile_id == profile_id).limit(1)) is not None
        for key in STORE_PLATFORMS.get(store.name, ())
    }
    return [key for key in ALL_PLATFORM_KEYS if key in connected]


def _to_date(value: Any) -> date | None:
    moment = from_timestamp(value)
    return moment.date() if moment else None


def _id_of(value: Any) -> int | None:
    if isinstance(value, dict):
        value = value.get("id")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _format_id(entry: dict[str, Any]) -> int | None:
    return _id_of(entry.get("date_format", entry.get("category")))


def _game_platform_ids(record: dict[str, Any]) -> set[int]:
    return {id_ for platform in record.get("platforms") or [] if (id_ := _id_of(platform)) is not None}


def release_on(record: dict[str, Any], platform_ids: set[int]) -> tuple[date, str, int | None] | None:
    """(date, precision, quarter) of the earliest dated release on these platforms; None when there is none."""
    dated = []
    for entry in record.get("release_dates") or []:
        if not isinstance(entry, dict) or _id_of(entry.get("platform")) not in platform_ids:
            continue
        when = _to_date(entry.get("date"))
        if when is not None and _format_id(entry) != TBD_FORMAT:
            dated.append((when, entry))
    if not dated:
        return None
    when, entry = min(dated, key=lambda item: item[0])
    format_id = _format_id(entry)
    precision, quarter = FORMATS.get(0 if format_id is None else format_id, ("day", None))
    return when, precision, quarter


def date_label(when: date | None, precision: str, quarter: int | None) -> str:
    if when is None:
        return "TBA"
    if precision == "year":
        return str(when.year)
    if precision == "quarter" and quarter:
        return f"Q{quarter} {when.year}"
    if precision == "month":
        return f"{calendar.month_abbr[when.month]} {when.year}"
    return f"{calendar.month_abbr[when.month]} {when.day}, {when.year}"


def group_key(when: date | None, now: date) -> str:
    if when is None:
        return "tba"
    if when <= now:
        return "out-now"
    months_ahead = (when.year - now.year) * 12 + when.month - now.month
    if months_ahead == 0:
        return "this-month"
    if months_ahead <= 3:
        return "next-3-months"
    return "later-this-year" if when.year == now.year else "next-year-and-later"


def _library_cards(db: Session, profile_id: int, igdb_ids: list[int]) -> dict[int, dict[str, Any]]:
    rows = db.execute(
        select(BoardCard.igdb_id, BoardCard.id, BoardColumn.id, BoardColumn.name)
        .join(BoardColumn, BoardColumn.id == BoardCard.column_id)
        .where(BoardCard.profile_id == profile_id, BoardCard.igdb_id.in_(igdb_ids))
    ).all()
    return {
        igdb_id: {"card_id": card_id, "column_id": column_id, "status": status}
        for igdb_id, card_id, column_id, status in rows
    }


def _save_new_games(db: Session, records: list[dict[str, Any]]) -> None:
    """Store the listed games that are not in the catalog yet, so their game page and Add to Wishlist work."""
    ids = [int(record["id"]) for record in records]
    stored = set(db.scalars(select(IGDBGame.igdb_id).where(IGDBGame.igdb_id.in_(ids))))
    new = [record for record in records if int(record["id"]) not in stored]
    if new:
        igdb.upsert_igdb_games(db, new)


def upcoming(
    db: Session, profile_id: int, on: date | None = None, platform_keys: list[str] | None = None
) -> dict[str, Any]:
    now = clamp_today(on)
    stored_keys = store_platform_keys(db, profile_id)
    selected = platform_keys or stored_keys or ALL_PLATFORM_KEYS
    selected_ids = {id_ for key in selected for id_ in PLATFORMS_BY_KEY[key].igdb_ids}
    all_ids = [id_ for platform in PLATFORMS for id_ in platform.igdb_ids]
    utc_today = today()
    candidates = igdb.upcoming_candidates(
        db, utc_today - timedelta(days=OUT_NOW_DAYS + 1), date(utc_today.year + YEARS_AHEAD, 12, 31), all_ids
    )
    cutoff = now - timedelta(days=OUT_NOW_DAYS)
    left_out = set(db.scalars(excluded_igdb_ids(profile_id)))
    entries = []
    for record in candidates:
        if int(record["id"]) in left_out:
            continue
        wanted = _game_platform_ids(record) & selected_ids
        if not wanted or not record.get("name"):
            continue
        release = release_on(record, selected_ids)
        if release is not None and release[0] < cutoff:
            continue
        entries.append((record, release, wanted))
    entries.sort(key=lambda e: (e[1][0] if e[1] else date.max, -(e[0].get("hypes") or 0), e[0]["name"].casefold()))
    _save_new_games(db, [record for record, _, _ in entries])
    library = _library_cards(db, profile_id, [int(record["id"]) for record, _, _ in entries])
    games_by_group: dict[str, list[dict[str, Any]]] = {key: [] for key, _ in GROUPS}
    for record, release, wanted in entries:
        when, precision, quarter = release or (None, "tba", None)
        cover = record.get("cover")
        games_by_group[group_key(when, now)].append(
            {
                "igdb_id": int(record["id"]),
                "title": record["name"],
                "cover_url": https_url(cover.get("url") if isinstance(cover, dict) else None),
                "release_date": when.isoformat() if when else None,
                "date_precision": precision,
                "date_label": date_label(when, precision, quarter),
                "released": when is not None and when <= now,
                "platforms": [p.label for p in PLATFORMS if wanted & set(p.igdb_ids)],
                "library": library.get(int(record["id"])),
            }
        )
    groups = [
        {"key": key, "label": label, "games": games_by_group[key]} for key, label in GROUPS if games_by_group[key]
    ]
    return {
        "today": now.isoformat(),
        "from": cutoff.isoformat(),
        "count": len(entries),
        "groups": groups,
        "platforms": {
            "available": [{"key": p.key, "label": p.label} for p in PLATFORMS],
            "selected": selected,
            "from_stores": platform_keys is None and bool(stored_keys),
        },
    }
