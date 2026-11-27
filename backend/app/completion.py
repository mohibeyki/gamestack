"""Completion of achievement lists: platinum, mastered, complete. One list is a Steam app or a PlayStation trophy list.

The rules are fixed and small:
- platinum: PlayStation, the platinum trophy is earned.
- complete: PlayStation, the platinum and every other trophy (DLC groups too) are earned.
- mastered: every achievement of the list is earned (and there is at least one) without a platinum trophy
  being involved, so a Steam app at 100% (Steam has no platinums) or a PlayStation list without one.
A game counts as platinumed when any of its lists is platinum, complete or mastered.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .achievements import library_achievements
from .models import BoardCard, aware


def status_of(store: str, total: int, earned: int, platinum_earned: bool) -> str | None:
    """ "complete", "platinum", "mastered" or None for one list; `complete` wins over `platinum`."""
    if store == "psn" and platinum_earned:
        return "complete" if earned == total else "platinum"
    if total > 0 and earned == total:
        return "mastered"
    return None


def kind_of(status: str | None) -> str | None:
    """The trophy case kind: "platinum" (platinum or complete), "mastered" or None."""
    return {"complete": "platinum", "platinum": "platinum", "mastered": "mastered"}.get(status or "")


def percent_of(summary: dict[str, Any]) -> int:
    return summary["earned"] * 100 // summary["total"] if summary["total"] else 0


def list_summaries(db: Session, profile_id: int, igdb_ids: set[int] | None = None) -> list[dict[str, Any]]:
    """One row per achievement list of a game on the profile's board, from one grouped query.

    Keys: igdb_id, store, game_key, total, earned, status, kind, earned_at (the platinum trophy's date, or the
    latest unlock; None when unknown) and rarest_rarity (the platinum trophy's rarity on PlayStation, else the
    lowest rarity of the list). `igdb_ids` narrows it to those games.
    """
    base = library_achievements(profile_id).subquery()
    platinum = (base.c.trophy_type == "platinum") & base.c.earned.is_(True)
    query = (
        select(
            base.c.igdb_id,
            base.c.store,
            base.c.game_key,
            func.count().label("total"),
            func.sum(case((base.c.earned.is_(True), 1), else_=0)).label("earned"),
            func.sum(case((platinum, 1), else_=0)).label("platinum_earned"),
            func.max(case((platinum, base.c.earned_at))).label("platinum_at"),
            func.max(case((base.c.earned.is_(True), base.c.earned_at))).label("last_at"),
            func.min(case((base.c.trophy_type == "platinum", base.c.rarity))).label("platinum_rarity"),
            func.min(base.c.rarity).label("lowest_rarity"),
        )
        .where(base.c.igdb_id.in_(select(BoardCard.igdb_id).where(BoardCard.profile_id == profile_id)))
        .group_by(base.c.igdb_id, base.c.store, base.c.game_key)
        .order_by(base.c.igdb_id, base.c.store, base.c.game_key)
    )
    if igdb_ids is not None:
        query = query.where(base.c.igdb_id.in_(igdb_ids))
    out = []
    for row in db.execute(query):
        total, earned = int(row.total), int(row.earned)
        status = status_of(row.store, total, earned, bool(row.platinum_earned))
        has_platinum = row.store == "psn" and bool(row.platinum_earned)
        out.append(
            {
                "igdb_id": row.igdb_id,
                "store": row.store,
                "game_key": row.game_key,
                "total": total,
                "earned": earned,
                "status": status,
                "kind": kind_of(status),
                "earned_at": aware(row.platinum_at if has_platinum else row.last_at),
                "rarest_rarity": row.platinum_rarity if has_platinum else row.lowest_rarity,
            }
        )
    return out


def platinum_dates(summaries: list[dict[str, Any]]) -> dict[int, datetime | None]:
    """igdb_id -> when the game was first platinumed (None when no list has a date), for platinumed games."""
    out: dict[int, datetime | None] = {}
    for row in summaries:
        if not row["kind"]:
            continue
        dates = [d for d in (out.get(row["igdb_id"]), row["earned_at"]) if d]
        out[row["igdb_id"]] = min(dates) if dates else None
    return out
