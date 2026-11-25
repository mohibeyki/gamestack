"""Upcoming releases: the profile's games that release soon (or just did), grouped by month.

Read from the local database only. IGDB can know a release as an exact day, a month, a quarter or just a year (its
`release_dates[].date_format`: 0 day, 1 month, 2 year, 3-6 Q1-Q4, 7 to be determined); the stored `release_date`
is the earliest date over all platforms and regions, and the precision of that entry is kept for display.
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .models import BoardCard, BoardColumn, IGDBGame, utcnow

RECENT_DAYS = 30  # games released within this many days still show, so a launch does not vanish on its day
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
PRECISION_RANK = {"day": 0, "month": 0, "quarter": 1, "year": 2}


def today() -> date:
    return utcnow().date()


def _to_date(value: Any) -> date | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc).date()
    except (ValueError, OSError, OverflowError):
        return None


def _format_id(entry: dict[str, Any]) -> int | None:
    value = entry.get("date_format", entry.get("category"))
    if isinstance(value, dict):
        value = value.get("id")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def release_of(game: IGDBGame) -> tuple[date, str, int | None] | None:
    """(date, precision, quarter) of the game's earliest known release, or None when it has none (or only TBD).

    Without IGDB's per-platform entries the stored date counts as an exact day.
    """
    entries = [e for e in (game.raw_data or {}).get("release_dates") or [] if isinstance(e, dict)]
    dated = [(d, e) for e in entries if (d := _to_date(e.get("date"))) is not None and _format_id(e) != TBD_FORMAT]
    if dated:
        when, entry = min(dated, key=lambda item: item[0])
        precision, quarter = FORMATS.get(_format_id(entry) if _format_id(entry) is not None else 0, ("day", None))
        return when, precision, quarter
    if entries:
        return None  # only undated or "to be determined" entries
    return (game.release_date, "day", None) if game.release_date is not None else None


def _period(when: date, precision: str, quarter: int | None) -> tuple[str, str, date]:
    """(group key, label, sort date) of the period a release falls in. A year or quarter sorts at its end, after
    the exact months it spans."""
    if precision == "year":
        return str(when.year), str(when.year), date(when.year, 12, 31)
    if precision == "quarter" and quarter:
        return (
            f"{when.year}-Q{quarter}",
            f"Q{quarter} {when.year}",
            date(when.year, quarter * 3, calendar.monthrange(when.year, quarter * 3)[1]),
        )
    return (
        f"{when.year}-{when.month:02d}",
        f"{calendar.month_name[when.month]} {when.year}",
        date(when.year, when.month, 1),
    )


def _label(when: date, precision: str, quarter: int | None) -> str:
    if precision == "year":
        return str(when.year)
    if precision == "quarter" and quarter:
        return f"Q{quarter} {when.year}"
    if precision == "month":
        return f"{calendar.month_abbr[when.month]} {when.year}"
    return f"{calendar.month_abbr[when.month]} {when.day}, {when.year}"


def _platforms(game: IGDBGame) -> list[str]:
    names: list[str] = []
    for platform in (game.raw_data or {}).get("platforms") or []:
        if isinstance(platform, dict):
            name = platform.get("abbreviation") or platform.get("name")
            if isinstance(name, str) and name and name not in names:
                names.append(name)
    return names


def clamp_today(requested: date | None) -> date:
    """The client's local date when given, kept within a day of UTC today (the furthest apart any time zones are)."""
    utc = today()
    if requested is None:
        return utc
    return max(utc - timedelta(days=1), min(utc + timedelta(days=1), requested))


def upcoming(db: Session, profile_id: int, on: date | None = None) -> dict[str, Any]:
    now = clamp_today(on)
    cutoff = now - timedelta(days=RECENT_DAYS)
    rows = db.execute(
        select(BoardCard, BoardColumn)
        .join(BoardColumn, BoardColumn.id == BoardCard.column_id)
        .join(IGDBGame, IGDBGame.igdb_id == BoardCard.igdb_id)
        .where(BoardCard.profile_id == profile_id, IGDBGame.release_date >= cutoff)
        .options(joinedload(BoardCard.game))
    ).all()
    groups: dict[str, dict[str, Any]] = {}
    for card, column in rows:
        game = card.game
        release = release_of(game)
        if release is None or release[0] < cutoff:
            continue
        when, precision, quarter = release
        key, label, start = _period(when, precision, quarter)
        group = groups.setdefault(
            key, {"key": key, "label": label, "_sort": (start, PRECISION_RANK[precision]), "games": []}
        )
        group["games"].append(
            {
                "igdb_id": game.igdb_id,
                "title": game.name,
                "cover_url": game.cover_url,
                "release_date": when.isoformat(),
                "date_precision": precision,
                "date_label": _label(when, precision, quarter),
                "released": when <= now,
                "platforms": _platforms(game),
                "card_id": card.id,
                "column_id": column.id,
                "status": column.name,
            }
        )
    ordered = sorted(groups.values(), key=lambda g: g["_sort"])
    for group in ordered:
        group.pop("_sort")
        group["games"].sort(key=lambda g: (g["release_date"], g["title"].casefold(), g["igdb_id"]))
    return {
        "today": now.isoformat(),
        "from": cutoff.isoformat(),
        "count": sum(len(g["games"]) for g in ordered),
        "groups": ordered,
    }
