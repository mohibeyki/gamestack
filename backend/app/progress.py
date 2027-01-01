from __future__ import annotations

import calendar
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .achievements import HIDDEN_NAME, sort_key
from .activity import gains
from .completion import has_progress, list_summaries, percent_of, platinum_dates
from .models import Achievement, BoardCard, BoardColumn, IGDBGame, Profile, aware, iso_utc, utcnow, visible_cards
from .stores import STORES
from .util import https_url

LIMIT = 20
MAYBE_FINISHED_LIMIT = 10
NEXT_LOCKED = 3
COLD_MIN_MINUTES = 60
COLD_MIN_DAYS = 30
COLD_MAX_DAYS = 365


ENDLESS = "endless"


FINISHED_STATUSES = {"finished", "completed"}

WISHLIST_STATUS = "wishlist"
CLOSED_STATUSES = FINISHED_STATUSES | {"gave up", "not gonna bother", WISHLIST_STATUS}
PLAYING_STATUSES = {"playing"}
NOT_STARTED_STATUSES = {"owned", "playlist"}
StatusMeaning = Literal["wishlist", "not_started", "playing", "closed", "custom"]


def status_meaning(name: str) -> StatusMeaning:
    name = name.strip().lower()
    if name == WISHLIST_STATUS:
        return "wishlist"
    if name in CLOSED_STATUSES:
        return "closed"
    if name in PLAYING_STATUSES:
        return "playing"
    return "not_started" if name in NOT_STARTED_STATUSES else "custom"


def column_names(db: Session, profile_id: int) -> dict[int, str]:
    rows = db.execute(select(BoardColumn.id, BoardColumn.name).where(BoardColumn.profile_id == profile_id))
    return {column_id: name.strip().lower() for column_id, name in rows}


def in_backlog(finish_date: Any, target: str | None, column_id: int, names: dict[int, str]) -> bool:
    return finish_date is None and names.get(column_id) not in CLOSED_STATUSES and target != ENDLESS


def backlog_cards(cards: list[BoardCard], names: dict[int, str]) -> list[BoardCard]:
    return [card for card in cards if in_backlog(card.finish_date, card.target, card.column_id, names)]


def without_endless(cards: list[BoardCard]) -> list[BoardCard]:
    return [card for card in cards if card.target != ENDLESS]


def _games(db: Session, igdb_ids: set[int]) -> dict[int, IGDBGame]:
    rows = db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_(igdb_ids)))
    return {g.igdb_id: g for g in rows}


def _game_fields(game: IGDBGame | None, igdb_id: int) -> dict[str, Any]:
    return {
        "igdb_id": igdb_id,
        "game_name": game.name if game else str(igdb_id),
        "cover_url": https_url(game.cover_url if game else None),
    }


def trophy_case(db: Session, summaries: list[dict[str, Any]]) -> dict[str, Any]:
    lists = [s for s in summaries if s["kind"]]
    games = _games(db, {s["igdb_id"] for s in lists})

    lists.sort(
        key=lambda s: (
            s["earned_at"] is None,
            -(s["earned_at"].timestamp() if s["earned_at"] else 0),
            _game_fields(games.get(s["igdb_id"]), s["igdb_id"])["game_name"].casefold(),
        )
    )
    by_year: dict[int, int] = {}
    for s in lists:
        if s["earned_at"]:
            by_year[s["earned_at"].year] = by_year.get(s["earned_at"].year, 0) + 1
    return {
        "trophy_case": [
            {
                **_game_fields(games.get(s["igdb_id"]), s["igdb_id"]),
                "store": s["store"],
                "game_key": s["game_key"],
                "kind": s["kind"],
                "no_achievements": s["no_achievements"],
                "earned_at": iso_utc(s["earned_at"]),
                "total": s["total"],
                "rarest_rarity": s["rarest_rarity"],
            }
            for s in lists
        ],
        "totals": {
            "platinum": sum(1 for s in lists if s["kind"] == "platinum"),
            "mastered": sum(1 for s in lists if s["kind"] == "mastered"),
            "by_year": [{"year": y, "count": n} for y, n in sorted(by_year.items())],
        },
    }


def _next_locked(db: Session, profile_id: int, summary: dict[str, Any]) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(Achievement).where(
            Achievement.profile_id == profile_id,
            Achievement.store == summary["store"],
            Achievement.game_key == summary["game_key"],
            Achievement.earned.is_(False),
        )
    ).all()
    rows.sort(key=sort_key)
    return [
        {
            "id": r.achievement_id,
            "name": HIDDEN_NAME if r.hidden else r.name,
            "rarity": r.rarity,
            "hidden": bool(r.hidden),
        }
        for r in rows[:NEXT_LOCKED]
    ]


def almost_there(db: Session, profile_id: int, summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    done = {s["igdb_id"] for s in summaries if s["kind"]}
    best: dict[int, dict[str, Any]] = {}
    for s in summaries:
        if s["igdb_id"] in done or s["total"] == 0 or s["earned"] * 2 < s["total"]:
            continue
        rank = (s["total"] - s["earned"], -percent_of(s))
        if s["igdb_id"] not in best or rank < best[s["igdb_id"]]["rank"]:
            best[s["igdb_id"]] = {**s, "rank": rank}
    chosen = sorted(best.values(), key=lambda s: (s["rank"], s["igdb_id"]))[:LIMIT]
    games = _games(db, {s["igdb_id"] for s in chosen})
    return [
        {
            **_game_fields(games.get(s["igdb_id"]), s["igdb_id"]),
            "store": s["store"],
            "game_key": s["game_key"],
            "earned": s["earned"],
            "total": s["total"],
            "percent": percent_of(s),
            "remaining": s["total"] - s["earned"],
            "next": _next_locked(db, profile_id, s),
        }
        for s in chosen
    ]


def playtime_minutes(db: Session, profile_id: int) -> dict[int, int]:
    out: dict[int, int] = {}
    for store in STORES:
        column = getattr(store.model, "playtime_forever", None)
        if column is None:
            continue
        query = select(store.model.igdb_id, column).where(
            store.model.profile_id == profile_id, store.model.igdb_id.is_not(None)
        )
        for igdb_id, minutes in db.execute(query):
            out[igdb_id] = out.get(igdb_id, 0) + (minutes or 0)
    return out


def _board_cards(db: Session, profile_id: int) -> list[BoardCard]:
    query = select(BoardCard).where(visible_cards(profile_id)).options(joinedload(BoardCard.game))
    return list(db.scalars(query))


def _unfinished_with_time(cards: list[BoardCard], played: dict[int, int]) -> list[tuple[BoardCard, float, float]]:
    return [
        (card, card.game.ttb_normally / 3600, played.get(card.igdb_id, 0) / 60)
        for card in cards
        if card.finish_date is None and (card.game.ttb_normally or 0) > 0
    ]


def quick_wins(unfinished: list[tuple[BoardCard, float, float]]) -> list[dict[str, Any]]:
    rows = []
    for card, main_hours, played_hours in unfinished:
        if played_hours >= main_hours:
            continue
        remaining = round(main_hours - played_hours, 1)
        rows.append(
            {
                "igdb_id": card.igdb_id,
                "game_name": card.game.name,
                "cover_url": https_url(card.game.cover_url),
                "main_hours": round(main_hours, 1),
                "played_hours": round(played_hours, 1),
                "remaining_hours": remaining,
            }
        )
    rows.sort(key=lambda r: (r["remaining_hours"], r["game_name"].casefold(), r["igdb_id"]))
    return rows[:LIMIT]


def maybe_finished(unfinished: list[tuple[BoardCard, float, float]]) -> list[dict[str, Any]]:
    found = [t for t in unfinished if t[2] >= t[1]]
    found.sort(key=lambda t: (-t[2], t[0].game.name.casefold(), t[0].igdb_id))
    return [
        {
            "card_id": card.id,
            "igdb_id": card.igdb_id,
            "game_name": card.game.name,
            "cover_url": https_url(card.game.cover_url),
            "main_hours": round(main_hours, 1),
            "played_hours": round(played_hours, 1),
        }
        for card, main_hours, played_hours in found[:MAYBE_FINISHED_LIMIT]
    ]


def targets(cards: list[BoardCard], played: dict[int, int], summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    done = {s["igdb_id"] for s in summaries if s["kind"]}
    best: dict[int, int] = {}
    for s in summaries:
        if has_progress(s):
            best[s["igdb_id"]] = max(best.get(s["igdb_id"], 0), percent_of(s))
    rows = []
    for card in cards:
        if card.target is None or card.target == ENDLESS:
            continue
        progress: int | None
        if card.target == "beat":
            met = card.finish_date is not None
            main_seconds = card.game.ttb_normally or 0
            progress = played.get(card.igdb_id, 0) * 60 * 100 // main_seconds if main_seconds > 0 else None
            if progress is not None:
                progress = min(progress, 100 if met else 99)
        else:
            met = card.igdb_id in done
            progress = best.get(card.igdb_id)
        rows.append(
            {
                "igdb_id": card.igdb_id,
                "game_name": card.game.name,
                "cover_url": https_url(card.game.cover_url),
                "target": card.target,
                "met": met,
                "progress": progress,
            }
        )
    rows.sort(
        key=lambda r: (
            r["met"],
            -(-1 if r["progress"] is None else r["progress"]),
            r["game_name"].casefold(),
            r["igdb_id"],
        )
    )
    return rows


def gone_cold(
    db: Session,
    profile_id: int,
    now: datetime | None = None,
    cards: list[BoardCard] | None = None,
    played: dict[int, int] | None = None,
) -> list[dict[str, Any]]:
    now = aware(now or utcnow())
    cards = without_endless(_board_cards(db, profile_id) if cards is None else cards)
    played = playtime_minutes(db, profile_id) if played is None else played
    last: dict[int, datetime] = {}
    for row, _gained, igdb_id in gains(db, profile_id, datetime(2000, 1, 1, tzinfo=timezone.utc), now=now):
        if igdb_id is not None:
            last[igdb_id] = max(aware(row.captured_at), last.get(igdb_id, aware(row.captured_at)))
    for store in STORES:
        column = getattr(store.model, "last_played_at", None)
        if column is None:
            continue
        query = select(store.model.igdb_id, column).where(
            store.model.profile_id == profile_id, store.model.igdb_id.is_not(None), column.is_not(None)
        )
        for igdb_id, when in db.execute(query):
            last[igdb_id] = max(aware(when), last.get(igdb_id, aware(when)))
    rows = []
    for card in cards:
        if card.finish_date is not None:
            continue
        minutes, when = played.get(card.igdb_id, 0), last.get(card.igdb_id)
        if minutes < COLD_MIN_MINUTES or when is None:
            continue
        days = (now - when).days
        if COLD_MIN_DAYS <= days <= COLD_MAX_DAYS:
            rows.append(
                {
                    "igdb_id": card.igdb_id,
                    "game_name": card.game.name,
                    "cover_url": https_url(card.game.cover_url),
                    "played_hours": round(minutes / 60, 1),
                    "last_played": iso_utc(when),
                    "days_ago": days,
                    "_minutes": minutes,
                }
            )
    rows.sort(key=lambda r: (-r["_minutes"], r["game_name"].casefold(), r["igdb_id"]))
    return [{k: v for k, v in r.items() if k != "_minutes"} for r in rows[:10]]


def pace(db: Session, profile_id: int, today: date | None = None) -> dict[str, Any]:
    today = today or utcnow().date()
    finish = BoardCard.finish_date
    dates = list(db.scalars(select(finish).where(visible_cards(profile_id), finish.is_not(None))))
    finished = sum(1 for d in dates if today - timedelta(days=365) < d <= today)
    backlog = len(backlog_cards(_board_cards(db, profile_id), column_names(db, profile_id)))
    per_month = round(finished / 12, 1)
    return {
        "finished_last_12_months": finished,
        "per_month": per_month,
        "backlog": backlog,
        "months_to_clear": -(-backlog * 10 // round(per_month * 10)) if per_month > 0 else None,
    }


def burndown(db: Session, profile_id: int, today: date | None = None) -> list[dict[str, Any]]:
    today = today or utcnow().date()
    months = []
    year, month = today.year, today.month
    for _ in range(12):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    months.reverse()
    rows = db.execute(
        select(BoardCard.created_at, BoardCard.finish_date, BoardCard.target, BoardCard.column_id).where(
            visible_cards(profile_id)
        )
    )
    names = column_names(db, profile_id)

    cards = [
        (
            aware(created).strftime("%Y-%m"),
            finished.strftime("%Y-%m") if finished else None,
            in_backlog(
                None, target, None if finished and names.get(column_id) in FINISHED_STATUSES else column_id, names
            ),
        )
        for created, finished, target, column_id in rows
    ]
    return [
        {
            "month": m,
            "added": sum(1 for created, _, _ in cards if created == m),
            "finished": sum(1 for _, finished, _ in cards if finished == m),
            "backlog": sum(
                1 for created, finished, open_ in cards if open_ and created <= m and (finished is None or finished > m)
            ),
        }
        for m in months
    ]


def completion(db: Session, profile: Profile) -> dict[str, Any]:
    summaries = list_summaries(db, profile.id)
    cards = _board_cards(db, profile.id)
    played = playtime_minutes(db, profile.id)
    unfinished = _unfinished_with_time(without_endless(cards), played)
    return {
        **trophy_case(db, summaries),
        "almost_there": almost_there(db, profile.id, summaries),
        "quick_wins": quick_wins(unfinished),
        "maybe_finished": maybe_finished(unfinished),
        "targets": targets(cards, played, summaries),
        "gone_cold": gone_cold(db, profile.id, cards=cards, played=played),
        "pace": pace(db, profile.id),
        "burndown": burndown(db, profile.id),
    }


def _goal(goal: int | None, done: int, today: date) -> dict[str, Any]:
    if goal is None:
        return {"goal": None, "done": done, "expected_by_now": None, "on_track": None}
    days = 366 if calendar.isleap(today.year) else 365
    expected = round(goal * today.timetuple().tm_yday / days, 1)
    return {"goal": goal, "done": done, "expected_by_now": expected, "on_track": done >= math.floor(expected)}


def goals(db: Session, profile: Profile, today: date | None = None) -> dict[str, Any]:
    today = today or utcnow().date()
    finish = BoardCard.finish_date
    dates = db.scalars(select(finish).where(visible_cards(profile.id), finish.is_not(None)))
    finished = sum(1 for d in dates if d.year == today.year)
    first = platinum_dates(list_summaries(db, profile.id))
    platinums = sum(1 for d in first.values() if d and d.year == today.year)
    return {
        "year": today.year,
        "finished": _goal(profile.goal_finished_per_year, finished, today),
        "platinums": _goal(profile.goal_platinums_per_year, platinums, today),
    }
