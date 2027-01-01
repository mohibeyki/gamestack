from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from .achievements import library_lists, status_of
from .models import (
    Achievement,
    BoardCard,
    SteamLibraryItem,
    aware,
    dismissed_igdb_ids,
    excluded_igdb_ids,
    visible_cards,
)


def kind_of(status: str | None) -> str | None:
    return {"complete": "platinum", "platinum": "platinum", "mastered": "mastered"}.get(status or "")


def percent_of(summary: dict[str, Any]) -> int:
    if summary.get("no_achievements"):
        return 100
    return summary["earned"] * 100 // summary["total"] if summary["total"] else 0


def has_progress(summary: dict[str, Any]) -> bool:
    return bool(summary["total"]) or bool(summary.get("no_achievements"))


def no_achievement_games(
    db: Session, profile_id: int, igdb_ids: set[int] | None = None, *, include_hidden: bool = False
) -> dict[int, str]:
    steam = SteamLibraryItem
    cards = BoardCard.profile_id == profile_id if include_hidden else visible_cards(profile_id)
    query = select(steam.igdb_id, steam.app_id).where(
        steam.profile_id == profile_id,
        steam.no_achievements.is_(True),
        steam.app_type == "game",
        steam.igdb_id.in_(select(BoardCard.igdb_id).where(cards)),
        steam.igdb_id.not_in(dismissed_igdb_ids(profile_id) if include_hidden else excluded_igdb_ids(profile_id)),
    )
    if igdb_ids is not None:
        query = query.where(steam.igdb_id.in_(igdb_ids))
    found: dict[int, str] = {}
    for igdb_id, app_id in db.execute(query.order_by(steam.app_id)):
        found.setdefault(igdb_id, app_id)
    if not found:
        return found
    listed = library_lists(profile_id, include_hidden).subquery()
    with_lists = set(db.scalars(select(listed.c.igdb_id).where(listed.c.igdb_id.in_(found)).distinct()))
    return {igdb_id: app_id for igdb_id, app_id in found.items() if igdb_id not in with_lists}


def list_summaries(
    db: Session, profile_id: int, igdb_ids: set[int] | None = None, include_hidden: bool = False
) -> list[dict[str, Any]]:
    earned = Achievement.earned.is_(True)
    platinum = (Achievement.trophy_type == "platinum") & earned
    base = library_lists(
        profile_id,
        include_hidden,
        func.count().label("total"),
        func.sum(case((earned, 1), else_=0)).label("earned"),
        func.sum(case((platinum, 1), else_=0)).label("platinum_earned"),
        func.max(case((platinum, Achievement.earned_at))).label("platinum_at"),
        func.max(case((earned, Achievement.earned_at))).label("last_at"),
        func.min(case((Achievement.trophy_type == "platinum", Achievement.rarity))).label("platinum_rarity"),
        func.min(Achievement.rarity).label("lowest_rarity"),
        func.min(
            case(
                (
                    Achievement.earned.is_not(True) & Achievement.trophy_type.is_distinct_from("platinum"),
                    Achievement.rarity,
                )
            )
        ).label("locked_rarity"),
    ).subquery()
    cards = BoardCard.profile_id == profile_id if include_hidden else visible_cards(profile_id)
    query = (
        select(
            base.c.igdb_id,
            base.c.store,
            base.c.game_key,
            func.sum(base.c.total).label("total"),
            func.sum(base.c.earned).label("earned"),
            func.sum(base.c.platinum_earned).label("platinum_earned"),
            func.max(base.c.platinum_at).label("platinum_at"),
            func.max(base.c.last_at).label("last_at"),
            func.min(base.c.platinum_rarity).label("platinum_rarity"),
            func.min(base.c.lowest_rarity).label("lowest_rarity"),
            func.min(base.c.locked_rarity).label("locked_rarity"),
        )
        .where(base.c.igdb_id.in_(select(BoardCard.igdb_id).where(cards)))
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
                "no_achievements": False,
                "earned_at": aware(row.platinum_at if has_platinum else row.last_at),
                "rarest_rarity": row.platinum_rarity if has_platinum else row.lowest_rarity,
                "locked_rarity": row.locked_rarity,
            }
        )
    for igdb_id, app_id in no_achievement_games(db, profile_id, igdb_ids, include_hidden=include_hidden).items():
        out.append(
            {
                "igdb_id": igdb_id,
                "store": "steam",
                "game_key": app_id,
                "total": 0,
                "earned": 0,
                "status": "none",
                "kind": "platinum",
                "no_achievements": True,
                "earned_at": None,
                "rarest_rarity": None,
                "locked_rarity": None,
            }
        )
    return out


def earliest(a: datetime | None, b: datetime | None) -> datetime | None:
    return min((d for d in (a, b) if d), default=None)


def platinum_dates(summaries: list[dict[str, Any]]) -> dict[int, datetime | None]:
    out: dict[int, datetime | None] = {}
    for row in summaries:
        if not row["kind"]:
            continue
        out[row["igdb_id"]] = earliest(out.get(row["igdb_id"]), row["earned_at"])
    return out
