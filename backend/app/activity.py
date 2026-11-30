"""Playtime history. Steam, PlayStation and Xbox report cumulative playtime only, so every sync stores a snapshot for
each item whose playtime changed, and activity is derived from the differences between consecutive snapshots.

The approximation: a positive difference is attributed to the day of the *later* snapshot, whenever the playing really
happened. With the daily automatic sync that is roughly a day of granularity; a game played over three days between
two syncs counts entirely on the day of the second sync. Gains are measured against each item's high-water mark:
a dip (a store reset or corrected total) counts as nothing and playtime only counts again once it passes the highest
value seen before, so a dip and recovery is never counted twice. The first snapshot of an item present when a store's
history began is a baseline: the playtime it already had is not activity. An item that first appears after that (a
new purchase) gets a 0-minute snapshot written just before its first real one, so what it was played in between
counts. Snapshots outlive their store item (they go with the profile); an item that no longer exists is attributed to
the game recorded in its snapshots. Days are UTC days.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .models import (
    IGDBGame,
    PlaytimeSnapshot,
    PSNLibraryItem,
    SteamLibraryItem,
    XboxLibraryItem,
    aware,
    excluded_igdb_ids,
    iso_utc,
    utcnow,
)
from .util import https_url

DEFAULT_DAYS = 90
MAX_DAYS = 366


def record_snapshots(
    db: Session,
    profile_id: int,
    store: str,
    items: Iterable[tuple[str, int | None, int | None]],
    now: datetime | None = None,
    new_keys: set[str] | None = None,
) -> int:
    """Store a snapshot for each (item_key, igdb_id, playtime minutes) whose playtime differs from its latest
    snapshot, or that has none yet (the baseline). Items without a playtime figure are skipped. Returns rows added.
    With `new_keys`, only those items count as new to the store; the others get a plain baseline."""
    items = [(key, igdb_id, minutes) for key, igdb_id, minutes in items if minutes is not None]
    if not items:
        return 0
    now = aware(now or utcnow()).astimezone(timezone.utc)  # SQLite would store the wall clock of another offset
    last_capture = db.scalar(
        select(func.max(PlaytimeSnapshot.captured_at)).where(
            PlaytimeSnapshot.profile_id == profile_id, PlaytimeSnapshot.store == store
        )
    )
    # An item new to a store with history was not there at its first capture: it started from nothing.
    zero_at = min(aware(last_capture), now - timedelta(microseconds=1)) if last_capture is not None else None
    latest_ids = (
        select(func.max(PlaytimeSnapshot.id))
        .where(PlaytimeSnapshot.profile_id == profile_id, PlaytimeSnapshot.store == store)
        .group_by(PlaytimeSnapshot.item_key)
    )
    last = {
        row.item_key: row.playtime_minutes
        for row in db.scalars(select(PlaytimeSnapshot).where(PlaytimeSnapshot.id.in_(latest_ids)))
    }
    added = 0
    for key, igdb_id, minutes in items:
        if last.get(key) == minutes:
            continue
        if key not in last and zero_at is not None and minutes > 0 and (new_keys is None or key in new_keys):
            db.add(
                PlaytimeSnapshot(
                    profile_id=profile_id,
                    store=store,
                    item_key=key,
                    igdb_id=igdb_id,
                    captured_at=zero_at,
                    playtime_minutes=0,
                )
            )
            added += 1
        db.add(
            PlaytimeSnapshot(
                profile_id=profile_id,
                store=store,
                item_key=key,
                igdb_id=igdb_id,
                captured_at=now,
                playtime_minutes=minutes,
            )
        )
        added += 1
    db.flush()
    return added


def _game_ids(db: Session, profile_id: int) -> dict[tuple[str, str], int]:
    """The current match of each matched store item, which wins over the one recorded in a snapshot."""
    ids: dict[tuple[str, str], int] = {}
    for app_id, igdb_id in db.execute(
        select(SteamLibraryItem.app_id, SteamLibraryItem.igdb_id).where(
            SteamLibraryItem.profile_id == profile_id, SteamLibraryItem.igdb_id.is_not(None)
        )
    ):
        ids[("steam", app_id)] = igdb_id
    for title_id, igdb_id in db.execute(
        select(PSNLibraryItem.title_id, PSNLibraryItem.igdb_id).where(
            PSNLibraryItem.profile_id == profile_id, PSNLibraryItem.igdb_id.is_not(None)
        )
    ):
        ids[("psn", title_id)] = igdb_id
    for title_id, igdb_id in db.execute(
        select(XboxLibraryItem.title_id, XboxLibraryItem.igdb_id).where(
            XboxLibraryItem.profile_id == profile_id, XboxLibraryItem.igdb_id.is_not(None)
        )
    ):
        ids[("xbox", title_id)] = igdb_id
    return ids


def _high_water(db: Session, profile_id: int, start: datetime) -> dict[tuple[str, str], int]:
    """Each item's highest playtime in snapshots before `start`."""
    return {
        (store, key): minutes
        for store, key, minutes in db.execute(
            select(PlaytimeSnapshot.store, PlaytimeSnapshot.item_key, func.max(PlaytimeSnapshot.playtime_minutes))
            .where(PlaytimeSnapshot.profile_id == profile_id, PlaytimeSnapshot.captured_at < start)
            .group_by(PlaytimeSnapshot.store, PlaytimeSnapshot.item_key)
        )
    }


def _increases(rows: list[PlaytimeSnapshot], previous: dict[tuple[str, str], int]):
    """(snapshot, minutes gained) for each snapshot, oldest first; `previous` is each item's high-water mark before
    them. Only what passes the highest value seen so far counts, so a dip and recovery is not counted twice."""
    high = dict(previous)
    for row in rows:
        key = (row.store, row.item_key)
        base = high.get(key)
        if base is None:
            high[key] = row.playtime_minutes  # baseline
        elif row.playtime_minutes > base:
            high[key] = row.playtime_minutes
            yield row, row.playtime_minutes - base


def _excluded(db: Session, profile_id: int) -> set[int]:
    return set(db.scalars(excluded_igdb_ids(profile_id)))


def window_start(days: int, now: datetime) -> datetime:
    """Midnight UTC of the first day of a window of `days` days that ends with today."""
    today = aware(now).astimezone(timezone.utc).date()
    return datetime.combine(today - timedelta(days=days - 1), time.min, tzinfo=timezone.utc)


def gains(db: Session, profile_id: int, start: datetime, end: datetime | None = None, now: datetime | None = None):
    """(snapshot, minutes gained, igdb_id or None) for every increase captured from `start` (until `end`, when given,
    exclusive) and not after `now`, oldest first. Increases are measured against each item's high-water mark before
    `start`. Games the profile removed from its library or hid are left out."""
    now = aware(now or utcnow())
    query = select(PlaytimeSnapshot).where(
        PlaytimeSnapshot.profile_id == profile_id, PlaytimeSnapshot.captured_at >= start
    )
    if end is not None:
        query = query.where(PlaytimeSnapshot.captured_at < end)
    rows = db.scalars(query.order_by(PlaytimeSnapshot.captured_at, PlaytimeSnapshot.id)).all()
    previous = _high_water(db, profile_id, start)
    game_ids = _game_ids(db, profile_id)
    excluded = _excluded(db, profile_id)
    return [
        (row, gained, igdb_id)
        for row, gained in _increases(rows, previous)
        if aware(row.captured_at) <= now
        for igdb_id in [game_ids.get((row.store, row.item_key), row.igdb_id)]
        if igdb_id not in excluded
    ]


def activity(db: Session, profile_id: int, days: int = DEFAULT_DAYS, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    start = window_start(days, now)
    by_day: dict[date, int] = defaultdict(int)
    by_game: dict[int, int] = defaultdict(int)
    last_active: dict[int, datetime] = {}
    for row, gained, igdb_id in gains(db, profile_id, start, now=now):
        when = aware(row.captured_at)
        by_day[when.astimezone(timezone.utc).date()] += gained
        if igdb_id is not None:
            by_game[igdb_id] += gained
            last_active[igdb_id] = max(when, last_active.get(igdb_id, when))
    first = start.date()
    day_list = [
        {"date": (first + timedelta(days=i)).isoformat(), "minutes": by_day.get(first + timedelta(days=i), 0)}
        for i in range(days)
    ]
    games = (
        {g.igdb_id: g for g in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_(list(by_game))))}
        if by_game
        else {}
    )
    listed = [
        {
            "igdb_id": igdb_id,
            "title": games[igdb_id].name if igdb_id in games else str(igdb_id),
            "cover_url": https_url(games[igdb_id].cover_url if igdb_id in games else None),
            "minutes": minutes,
            "last_active": iso_utc(last_active[igdb_id]),
        }
        for igdb_id, minutes in by_game.items()
    ]
    listed.sort(key=lambda g: (-g["minutes"], g["title"].lower(), g["igdb_id"]))
    return {
        "days": days,
        "from": first.isoformat(),
        "to": (first + timedelta(days=days - 1)).isoformat(),
        "total_minutes": sum(by_day.values()),
        "by_day": day_list,
        "games": listed,
    }


def game_history(db: Session, profile_id: int, igdb_id: int) -> list[dict[str, Any]]:
    """Cumulative playtime of one game over time (all its store items added up): one point per capture time, with
    every item carried forward at its latest value. It starts at the first capture where every item has a snapshot,
    so an item's baseline joining later does not look like a climb."""
    game_ids = _game_ids(db, profile_id)
    keys = {key[1] for key, matched in game_ids.items() if matched == igdb_id}
    rows = [
        row
        for row in db.scalars(
            select(PlaytimeSnapshot)
            .where(
                PlaytimeSnapshot.profile_id == profile_id,
                or_(PlaytimeSnapshot.igdb_id == igdb_id, PlaytimeSnapshot.item_key.in_(keys)),
            )
            .order_by(PlaytimeSnapshot.captured_at, PlaytimeSnapshot.id)
        )
        if game_ids.get((row.store, row.item_key), row.igdb_id) == igdb_id
    ]
    first: dict[tuple[str, str], datetime] = {}
    for row in rows:
        first.setdefault((row.store, row.item_key), aware(row.captured_at))
    if not rows:
        return []
    ready = max(first.values())
    current: dict[tuple[str, str], int] = {}
    points: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        current[(row.store, row.item_key)] = row.playtime_minutes
        when = aware(row.captured_at)
        if index + 1 < len(rows) and aware(rows[index + 1].captured_at) == when:
            continue  # more snapshots at this capture time: emit once, after all of them
        if when >= ready:
            points.append({"date": iso_utc(row.captured_at), "minutes": sum(current.values())})
    return points
