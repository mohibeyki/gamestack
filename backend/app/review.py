"""Year in review: one profile's year from the local database (finished games, trophies, playtime, additions).

Everything is read from stored data; nothing talks to a store or to IGDB. Dates and months are UTC. Playtime comes
from the snapshot history (see activity.py), which only exists since that feature shipped, so a year before the
first snapshot has no playtime and the year the history started has partial playtime.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, func, or_, select
from sqlalchemy.orm import Session, defer, joinedload

from . import activity
from .achievements import _unlock_out, library_achievements
from .models import Achievement, BoardCard, IGDBGame, PlaytimeSnapshot, aware, dismissed_igdb_ids, iso_utc, utcnow

MIN_YEAR, MAX_YEAR = 1970, 2100
ADDED_LISTED = 48  # the count is exact; only this many covers are listed
TOP_PLAYED = 10
TOP_GENRES = 6


def _bounds(year: int) -> tuple[datetime, datetime]:
    return datetime(year, 1, 1, tzinfo=timezone.utc), datetime(year + 1, 1, 1, tzinfo=timezone.utc)


def _game(game: IGDBGame | None, igdb_id: int) -> dict[str, Any]:
    return {
        "igdb_id": igdb_id,
        "title": game.name if game else str(igdb_id),
        "cover_url": game.cover_url if game else None,
    }


def _genres(game: IGDBGame) -> list[str]:
    names = []
    for genre in (game.raw_data or {}).get("genres") or []:
        if isinstance(genre, dict) and isinstance(genre.get("name"), str):
            names.append(genre["name"])
    return names


def _years(db: Session, column, query=None, *where) -> set[int]:
    """Distinct UTC years of a date or timestamp column, computed by the database (SQLite and PostgreSQL).
    `query` is a select to narrow (default: the column's table); NULLs are skipped."""
    expr = column
    if db.get_bind().dialect.name == "postgresql" and isinstance(column.type, DateTime):
        expr = func.timezone("UTC", column)  # extract() would otherwise use the session's time zone
    base = select(column) if query is None else query
    rows = db.execute(base.with_only_columns(func.extract("year", expr)).where(column.is_not(None), *where).distinct())
    return {int(year) for (year,) in rows}


def years_with_data(db: Session, profile_id: int) -> list[int]:
    """Years (ascending) with a finish date, an unlock, an added game or a playtime snapshot."""
    cards = BoardCard.profile_id == profile_id
    years = _years(db, BoardCard.finish_date, None, cards)
    years |= _years(db, BoardCard.created_at, None, cards)
    years |= _years(db, Achievement.earned_at, library_achievements(profile_id), Achievement.earned.is_(True))
    years |= _years(
        db,
        PlaytimeSnapshot.captured_at,
        None,
        PlaytimeSnapshot.profile_id == profile_id,
        or_(PlaytimeSnapshot.igdb_id.is_(None), PlaytimeSnapshot.igdb_id.not_in(dismissed_igdb_ids(profile_id))),
    )
    return sorted(y for y in years if MIN_YEAR <= y <= MAX_YEAR)


def _perfect(db: Session, profile_id: int, start: datetime, end: datetime, games: dict[int, IGDBGame]):
    """Platinum trophies and completed lists (every achievement earned) whose last unlock falls in the year."""
    lists = {
        (row.store, row.game_key): igdb_id
        for row, igdb_id in db.execute(
            library_achievements(profile_id).where(
                Achievement.earned.is_(True), Achievement.earned_at >= start, Achievement.earned_at < end
            )
        )
    }
    if not lists:
        return []
    rows: dict[tuple[str, str], list[Achievement]] = defaultdict(list)
    for row in db.scalars(
        select(Achievement).where(
            Achievement.profile_id == profile_id, Achievement.game_key.in_({key for _, key in lists})
        )
    ):
        if (row.store, row.game_key) in lists:
            rows[(row.store, row.game_key)].append(row)
    events = []
    for (store, key), igdb_id in lists.items():
        rs = rows[(store, key)]
        platinum = [r for r in rs if r.trophy_type == "platinum"]
        if platinum:  # PlayStation: the platinum is the completion, DLC groups come after it
            done = [r for r in platinum if r.earned and r.earned_at]
            when, kind = (aware(done[0].earned_at), "platinum") if done else (None, None)
        elif rs and all(r.earned for r in rs):
            stamps = [aware(r.earned_at) for r in rs if r.earned_at]
            when, kind = (max(stamps), "complete") if stamps else (None, None)
        else:
            continue
        if when is not None and start <= when < end:
            events.append(
                {**_game(games.get(igdb_id), igdb_id), "store": store, "kind": kind, "earned_at": iso_utc(when)}
            )
    events.sort(key=lambda e: (e["earned_at"], e["title"].lower(), e["igdb_id"]))
    return events


def review(db: Session, profile_id: int, year: int, now: datetime | None = None) -> dict[str, Any]:
    now = aware(now or utcnow())
    start, end = _bounds(year)

    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile_id)
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
    ).all()
    finished_cards = sorted(
        (c for c in cards if c.finish_date and c.finish_date.year == year),
        key=lambda c: (c.finish_date, c.game.name.lower(), c.igdb_id),
    )
    added_cards = sorted(
        (c for c in cards if start <= aware(c.created_at) < end), key=lambda c: (aware(c.created_at), c.igdb_id)
    )
    finished_by_month = Counter(c.finish_date.month for c in finished_cards)
    finished_raw = (  # genres are only needed for the year's finished games
        db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_({c.igdb_id for c in finished_cards})))
        if finished_cards
        else []
    )
    genre_counts = Counter(name for game in finished_raw for name in set(_genres(game)))

    unlocks = db.execute(
        library_achievements(profile_id).where(
            Achievement.earned.is_(True), Achievement.earned_at >= start, Achievement.earned_at < end
        )
    ).all()
    unlocks_by_month = Counter(aware(row.earned_at).month for row, _ in unlocks)
    rare = [(row, igdb_id) for row, igdb_id in unlocks if row.rarity is not None]
    rarest = min(rare, key=lambda p: (p[0].rarity, p[0].earned_at, p[0].id), default=None)

    first_snapshot = db.scalar(
        select(func.min(PlaytimeSnapshot.captured_at)).where(PlaytimeSnapshot.profile_id == profile_id)
    )
    first_snapshot = aware(first_snapshot) if first_snapshot else None
    available = first_snapshot is not None and first_snapshot < end and start <= now
    minutes_by_month: Counter = Counter()
    minutes_by_game: Counter = Counter()
    if available:
        for row, gained, igdb_id in activity.gains(db, profile_id, start, end, now):
            minutes_by_month[aware(row.captured_at).month] += gained
            if igdb_id is not None:
                minutes_by_game[igdb_id] += gained

    wanted = (
        {c.igdb_id for c in finished_cards}
        | {c.igdb_id for c in added_cards[:ADDED_LISTED]}
        | {i for _, i in unlocks}
        | set(minutes_by_game)
    )
    games = (
        {
            g.igdb_id: g
            for g in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_(wanted)).options(defer(IGDBGame.raw_data)))
        }
        if wanted
        else {}
    )
    perfect = _perfect(db, profile_id, start, end, games)
    top = sorted(
        minutes_by_game.items(), key=lambda p: (-p[1], games[p[0]].name.lower() if p[0] in games else "", p[0])
    )
    total = sum(minutes_by_month.values())

    return {
        "year": year,
        "years": years_with_data(db, profile_id),
        "empty": not (finished_cards or added_cards or unlocks or total),
        "finished": {
            "count": len(finished_cards),
            "games": [
                {
                    **_game(c.game, c.igdb_id),
                    "finish_date": c.finish_date.isoformat(),
                    "user_rating": c.user_rating,
                }
                for c in finished_cards
            ],
        },
        "perfect": {
            "count": len(perfect),
            "platinums": sum(1 for e in perfect if e["kind"] == "platinum"),
            "games": perfect,
        },
        "achievements": {
            "unlocked": len(unlocks),
            "rarest": _unlock_out(rarest[0], games[rarest[1]]) if rarest and rarest[1] in games else None,
        },
        # `available` is false (and the figures null) when no snapshot predates the end of the year; `partial` is
        # true when history began during the year, so the total misses the months before it.
        "playtime": {
            "available": available,
            "partial": bool(available and first_snapshot > start),
            "total_minutes": total if available else None,
            "top_games": [{**_game(games.get(i), i), "minutes": m} for i, m in top[:TOP_PLAYED] if m > 0],
        },
        "added": {
            "count": len(added_cards),
            "games": [_game(c.game, c.igdb_id) for c in added_cards[:ADDED_LISTED]],
        },
        "genres": [
            {"name": name, "count": count}
            for name, count in sorted(genre_counts.items(), key=lambda p: (-p[1], p[0].lower()))[:TOP_GENRES]
        ],
        "by_month": [
            {
                "month": f"{year:04d}-{m:02d}",
                "finished": finished_by_month.get(m, 0),
                "unlocks": unlocks_by_month.get(m, 0),
                "minutes": minutes_by_month.get(m, 0) if available else None,
            }
            for m in range(1, 13)
        ],
    }
