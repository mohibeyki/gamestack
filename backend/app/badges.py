"""Badges: fixed tiers worked out live from the data on every request. Nothing is stored.

Most badges count events (a finished game, an unlock, ...). The date of tier N is the date of the N-th event
in date order; events without a date sort last and give a null `earned_at`.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .achievements import library_achievements
from .completion import list_summaries, platinum_dates
from .models import BoardCard, aware, iso_utc

MILESTONE_LIMIT = 30

BADGES = [
    ("finisher", "Finisher", "Games finished", [1, 10, 25, 50, 100]),
    ("platinum", "Platinum", "Games platinumed or mastered", [1, 5, 10, 25, 50]),
    ("hunter", "Hunter", "Achievements unlocked", [100, 500, 1000, 2500, 5000]),
    ("rare", "Rare find", "Unlocks under 5% rarity", [1, 10, 25, 50, 100]),
    ("ultra_rare", "Ultra rare", "Unlocks under 1% rarity", [1, 5, 10, 25]),
    ("streak", "Streak", "Longest run of consecutive months with a finished game", [3, 6, 12]),
    ("two_stores", "Both worlds", "Platinum or mastered on both Steam and PlayStation", [2]),
    ("collector", "Collector", "Games on the board", [50, 100, 250, 500, 1000]),
]


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _in_order(events: list[datetime | None]) -> list[datetime | None]:
    return sorted(events, key=lambda d: (d is None, d or datetime.min.replace(tzinfo=timezone.utc)))


def _streak(finish_dates: list[date]) -> tuple[int, dict[int, datetime]]:
    """Longest run of consecutive calendar months with a finish, and for each run length the first month
    (its first day) in which any run reached it."""
    months = sorted({d.year * 12 + d.month - 1 for d in finish_dates})
    longest, run, reached = 0, 0, {}
    for i, month in enumerate(months):
        run = run + 1 if i and months[i - 1] == month - 1 else 1
        longest = max(longest, run)
        reached.setdefault(run, datetime(month // 12, month % 12 + 1, 1, tzinfo=timezone.utc))
    return longest, reached


def _two_stores(summaries: list[dict[str, Any]]) -> tuple[int, datetime | None]:
    """Stores with a platinum or mastered list, and when the second one came (None while a date is missing)."""
    first: dict[str, datetime | None] = {}
    for s in summaries:
        if not s["kind"] or s["store"] not in ("steam", "psn"):
            continue
        dates = [d for d in (first.get(s["store"]), s["earned_at"]) if d]
        first[s["store"]] = min(dates) if dates else None
    both = len(first) == 2 and all(first.values())
    return len(first), max(first.values()) if both else None  # type: ignore[type-var]


def _badge(spec: tuple, value: int, dates_by_tier: dict[int, datetime | None]) -> dict[str, Any]:
    badge_id, name, description, tiers = spec
    reached = [t for t in tiers if value >= t]
    return {
        "id": badge_id,
        "name": name,
        "description": description,
        "tiers": tiers,
        "value": value,
        "tier": len(reached),
        "next": next((t for t in tiers if value < t), None),
        "earned": [
            {"tier": i + 1, "threshold": t, "earned_at": iso_utc(dates_by_tier.get(t))} for i, t in enumerate(reached)
        ],
    }


def _by_events(spec: tuple, events: list[datetime | None]) -> dict[str, Any]:
    ordered = _in_order(events)
    return _badge(spec, len(ordered), {t: ordered[t - 1] for t in spec[3] if t <= len(ordered)})


def badges(db: Session, profile_id: int) -> dict[str, Any]:
    cards = db.execute(
        select(BoardCard.finish_date, BoardCard.created_at).where(BoardCard.profile_id == profile_id)
    ).all()
    finish_dates = [f for f, _ in cards if f]
    base = library_achievements(profile_id).subquery()
    unlocks = db.execute(select(base.c.earned_at, base.c.rarity).where(base.c.earned.is_(True))).all()
    summaries = list_summaries(db, profile_id)
    spec = {s[0]: s for s in BADGES}
    longest, reached = _streak(finish_dates)
    stores, second_store_at = _two_stores(summaries)
    out = [
        _by_events(spec["finisher"], [_midnight(d) for d in finish_dates]),
        _by_events(spec["platinum"], list(platinum_dates(summaries).values())),
        _by_events(spec["hunter"], [aware(when) for when, _ in unlocks]),
        _by_events(spec["rare"], [aware(when) for when, rarity in unlocks if rarity is not None and rarity < 5]),
        _by_events(spec["ultra_rare"], [aware(when) for when, rarity in unlocks if rarity is not None and rarity < 1]),
        _badge(spec["streak"], longest, reached),
        _badge(spec["two_stores"], stores, {2: second_store_at}),
        _by_events(spec["collector"], [aware(created) for _, created in cards]),
    ]
    return {"badges": out, "milestones": _milestones(out)}


def _milestones(badges_out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [
        {
            "badge_id": b["id"],
            "name": b["name"],
            "tier": e["tier"],
            "threshold": e["threshold"],
            "earned_at": e["earned_at"],
        }
        for b in badges_out
        for e in b["earned"]
    ]
    dated = sorted(
        (r for r in rows if r["earned_at"]), key=lambda r: datetime.fromisoformat(r["earned_at"]), reverse=True
    )
    undated = [r for r in rows if not r["earned_at"]]
    return (dated + undated)[:MILESTONE_LIMIT]
