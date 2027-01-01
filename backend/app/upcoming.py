from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import igdb
from .models import BoardCard, BoardColumn, IGDBGame, excluded_igdb_ids, utcnow, visible_cards
from .stores import STORES
from .util import from_timestamp, https_url

OUT_NOW_DAYS = 14
YEARS_AHEAD = 2
TBD_FORMAT = igdb.TBD_FORMAT
CATALOG_REFRESH_DAYS = 1
CARD_REFRESH_LIMIT = 3 * igdb.GAME_BATCH_SIZE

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
    label: str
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
    utc = today()
    if requested is None:
        return utc
    return max(utc - timedelta(days=1), min(utc + timedelta(days=1), requested))


def parse_platform_keys(text: str | None) -> list[str] | None:
    keys = [key.strip() for key in (text or "").split(",") if key.strip()]
    unknown = [key for key in keys if key not in PLATFORMS_BY_KEY]
    if unknown:
        raise ValueError(f"Unknown platform: {', '.join(unknown)}. Use: {', '.join(ALL_PLATFORM_KEYS)}")
    return [key for key in ALL_PLATFORM_KEYS if key in keys] or None


def store_platform_keys(db: Session, profile_id: int) -> list[str]:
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


def period_span(when: date, precision: str, quarter: int | None) -> tuple[date, date]:
    if precision == "year":
        return date(when.year, 1, 1), date(when.year, 12, 31)
    if precision == "quarter" and quarter:
        last_month = quarter * 3
        return date(when.year, last_month - 2, 1), date(
            when.year, last_month, calendar.monthrange(when.year, last_month)[1]
        )
    if precision == "month":
        return date(when.year, when.month, 1), date(
            when.year, when.month, calendar.monthrange(when.year, when.month)[1]
        )
    return when, when


def release_on(record: dict[str, Any], platform_ids: set[int], now: date) -> tuple[date, str, int | None] | None:
    dated = []
    for entry in record.get("release_dates") or []:
        if not isinstance(entry, dict) or _id_of(entry.get("platform")) not in platform_ids:
            continue
        when = _to_date(entry.get("date"))
        format_id = _format_id(entry)
        if when is None or format_id == TBD_FORMAT:
            continue
        precision, quarter = FORMATS.get(0 if format_id is None else format_id, ("day", None))
        dated.append((when, precision, quarter, period_span(when, precision, quarter)[1] < now))
    open_ones = [item for item in dated if not item[3] or item[1] == "day"]
    if not open_ones:
        return None
    when, precision, quarter, _ = min(open_ones, key=lambda item: item[0])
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


def _coming_group(target: date, now: date) -> str:
    months_ahead = (target.year - now.year) * 12 + target.month - now.month
    if months_ahead == 0:
        return "this-month"
    if months_ahead <= 3:
        return "next-3-months"
    return "later-this-year" if target.year == now.year else "next-year-and-later"


def group_key(release: tuple[date, str, int | None] | None, now: date) -> str:
    if release is None:
        return "tba"
    when, precision, quarter = release
    if precision == "day":
        return "out-now" if when <= now else _coming_group(when, now)
    if precision == "year":
        return "later-this-year" if when.year == now.year else "next-year-and-later"
    return _coming_group(max(period_span(when, precision, quarter)[0], now), now)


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


def _library_records(
    db: Session, profile_id: int, platform_ids: set[int], now: date, cutoff: date, last_day: date
) -> list[dict[str, Any]]:
    owned = select(BoardCard.igdb_id).where(visible_cards(profile_id))
    rows = db.execute(
        select(IGDBGame.igdb_id, IGDBGame.raw_data["release_dates"]).where(
            IGDBGame.igdb_id.in_(owned), IGDBGame.release_date <= last_day
        )
    ).all()
    wanted = []
    for igdb_id, release_dates in rows:
        release = release_on({"release_dates": release_dates}, platform_ids, now)
        if release is not None and not _is_past(release, cutoff):
            wanted.append(igdb_id)
    records = db.scalars(select(IGDBGame.raw_data).where(IGDBGame.igdb_id.in_(wanted)))
    return [record for record in records if record.get("id")]


def _is_past(release: tuple[date, str, int | None] | None, cutoff: date) -> bool:
    return release is not None and release[1] == "day" and release[0] < cutoff


def _refresh_catalog(db: Session, records: list[dict[str, Any]]) -> None:
    ids = [int(record["id"]) for record in records]
    saved_at = dict(db.execute(select(IGDBGame.igdb_id, IGDBGame.fetched_at).where(IGDBGame.igdb_id.in_(ids))).all())
    stale_before = utcnow() - timedelta(days=CATALOG_REFRESH_DAYS)
    stale = [
        record
        for record in records
        if (fetched_at := saved_at.get(int(record["id"]))) is None or fetched_at < stale_before
    ]
    if stale:
        igdb.upsert_igdb_games(db, stale)


def out_now_card_ids(db: Session, profile_id: int, on: date | None = None) -> list[int]:
    now = clamp_today(on)
    first_day = now - timedelta(days=OUT_NOW_DAYS)
    all_platform_ids = {id_ for platform in PLATFORMS for id_ in platform.igdb_ids}
    rows = db.execute(
        select(BoardCard.id, IGDBGame.raw_data["release_dates"])
        .join(BoardColumn, BoardColumn.id == BoardCard.column_id)
        .join(IGDBGame, IGDBGame.igdb_id == BoardCard.igdb_id)
        .where(
            visible_cards(profile_id),
            func.lower(BoardColumn.name) == "wishlist",
            IGDBGame.release_date <= now,
        )
    ).all()
    released = []
    for card_id, release_dates in rows:
        release = release_on({"release_dates": release_dates}, all_platform_ids, now)
        if release is not None and release[1] == "day" and first_day <= release[0] <= now:
            released.append((release[0], card_id))
    return [card_id for _, card_id in sorted(released, reverse=True)]


def _window(on: date) -> tuple[date, date]:
    since = on - timedelta(days=OUT_NOW_DAYS + 1)
    return since - timedelta(days=since.weekday()), date(on.year + YEARS_AHEAD, 12, 31)


def _candidates(db: Session, on: date, refresh: bool = False) -> list[dict[str, Any]]:
    since, until = _window(on)
    all_ids = [id_ for platform in PLATFORMS for id_ in platform.igdb_ids]
    return igdb.upcoming_candidates(db, since, until, all_ids, refresh)


def _date_may_change(release_date: date | None, release_dates: list[Any] | None) -> bool:
    now = today()
    if release_date is None or release_date >= now - timedelta(days=OUT_NOW_DAYS + 1):
        return True
    oldest = now - timedelta(days=igdb.IMPRECISE_LOOKBACK_DAYS)
    return any(
        _format_id(entry) in igdb.IMPRECISE_FORMATS and (when := _to_date(entry.get("date"))) and when >= oldest
        for entry in release_dates or []
        if isinstance(entry, dict)
    )


def _refresh_carded(db: Session) -> int:
    rows = db.execute(
        select(IGDBGame.igdb_id, IGDBGame.release_date, IGDBGame.raw_data["release_dates"])
        .where(
            IGDBGame.igdb_id.in_(select(BoardCard.igdb_id)),
            IGDBGame.fetched_at < utcnow() - timedelta(days=CATALOG_REFRESH_DAYS),
        )
        .order_by(IGDBGame.fetched_at)
    ).all()
    ids = [igdb_id for igdb_id, released, release_dates in rows if _date_may_change(released, release_dates)]
    ids = ids[:CARD_REFRESH_LIMIT]
    if ids:
        igdb.refresh_games(db, ids)
    return len(ids)


def refresh_cache(db: Session) -> dict[str, int]:
    utc_today = today()
    days = {_window(on): on for on in (utc_today + timedelta(days=1), utc_today)}.values()
    games = 0
    for on in days:
        candidates = _candidates(db, on, refresh=True)
        _refresh_catalog(db, candidates)
        games += len(candidates)
    return {"windows": len(days), "games": games, "library_games": _refresh_carded(db)}


def upcoming(
    db: Session, profile_id: int, on: date | None = None, platform_keys: list[str] | None = None
) -> dict[str, Any]:
    now = clamp_today(on)
    stored_keys = store_platform_keys(db, profile_id)
    selected = platform_keys or stored_keys or ALL_PLATFORM_KEYS
    selected_ids = {id_ for key in selected for id_ in PLATFORMS_BY_KEY[key].igdb_ids}
    utc_today = today()
    last_day = date(utc_today.year + YEARS_AHEAD, 12, 31)
    candidates = _candidates(db, utc_today)
    from_igdb = {int(record["id"]) for record in candidates}
    cutoff = now - timedelta(days=OUT_NOW_DAYS)
    library_records = _library_records(db, profile_id, selected_ids, now, cutoff, last_day)
    left_out = set(db.scalars(excluded_igdb_ids(profile_id)))
    entries = []
    library_only = [record for record in library_records if int(record["id"]) not in from_igdb]
    for record in candidates + library_only:
        if int(record["id"]) in left_out:
            continue
        wanted = _game_platform_ids(record) & selected_ids
        if not wanted or not record.get("name"):
            continue
        release = release_on(record, selected_ids, now)
        if _is_past(release, cutoff):
            continue
        entries.append((record, release, wanted))
    entries.sort(key=lambda e: (e[1][0] if e[1] else date.max, -(e[0].get("hypes") or 0), e[0]["name"].casefold()))
    _refresh_catalog(db, [record for record, _, _ in entries if int(record["id"]) in from_igdb])
    library = _library_cards(db, profile_id, [int(record["id"]) for record, _, _ in entries])
    games_by_group: dict[str, list[dict[str, Any]]] = {key: [] for key, _ in GROUPS}
    for record, release, wanted in entries:
        when, precision, quarter = release or (None, "tba", None)
        cover = record.get("cover")
        games_by_group[group_key(release, now)].append(
            {
                "igdb_id": int(record["id"]),
                "title": record["name"],
                "cover_url": https_url(cover.get("url") if isinstance(cover, dict) else None),
                "release_date": when.isoformat() if when else None,
                "date_precision": precision,
                "date_label": date_label(when, precision, quarter),
                "released": precision == "day" and when is not None and when <= now,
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
