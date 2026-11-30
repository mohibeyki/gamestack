"""Per-achievement data (Steam and Xbox achievements, PlayStation trophies): storage and read models.

Everything is scoped to a profile. The read models back `GET /api/v1/games/{igdb_id}/achievements`,
`GET /api/v1/achievements/recent`, the stats panel and the JSON export. Nothing here talks to a store.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, case, delete, func, select
from sqlalchemy.orm import Session

from .models import (
    Achievement,
    IGDBGame,
    PSNLibraryItem,
    SteamLibraryItem,
    TrophyGroup,
    XboxLibraryItem,
    aware,
    dismissed_igdb_ids,
    excluded_igdb_ids,
    iso_utc,
    utcnow,
)
from .util import https_url, steam_image_url

HIDDEN_NAME = "Hidden achievement"
TROPHY_TYPES = ("platinum", "gold", "silver", "bronze")
MAX_RECENT = 200


def all_earned(item: Any) -> bool:
    return bool(item.achievements_total) and (item.achievements_earned or 0) >= item.achievements_total


def icon_url(url: Any) -> str | None:
    """An achievement icon URL to store or serve: Steam's legacy image path moved to the current one, then the
    image host check."""
    return https_url(steam_image_url(url))


# ---------------------------------------------------------------------------------------------------
# storage (used by the syncs)


def replace_achievements(
    db: Session, profile_id: int, store: str, item_key: str, game_key: str, items: list[dict[str, Any]]
) -> None:
    """Make the stored list for one game match `items` (dicts with the Achievement column names)."""
    existing = {
        row.achievement_id: row
        for row in db.scalars(
            select(Achievement).where(
                Achievement.profile_id == profile_id, Achievement.store == store, Achievement.game_key == game_key
            )
        )
    }
    seen: set[str] = set()
    for item in items:
        key = str(item["achievement_id"])[:128]
        if key in seen:
            continue
        seen.add(key)
        row = existing.get(key)
        if row is None:
            row = Achievement(profile_id=profile_id, store=store, game_key=game_key, achievement_id=key)
            db.add(row)
        row.item_key = item_key
        row.name = (str(item.get("name") or key))[:500]
        row.description = item.get("description") or None
        row.icon_url = icon_url(item.get("icon_url"))
        row.icon_locked_url = icon_url(item.get("icon_locked_url"))
        row.hidden = bool(item.get("hidden"))
        row.earned = bool(item.get("earned"))
        row.earned_at = item.get("earned_at") if row.earned else None
        row.rarity = item.get("rarity")
        row.trophy_type = item.get("trophy_type")
        row.group_id = item.get("group_id")
    for key, row in existing.items():
        if key not in seen:
            db.delete(row)
    db.flush()


def replace_trophy_groups(db: Session, np_id: str, groups: list[dict[str, Any]]) -> None:
    """Make the stored group names of one trophy list match `groups` (dicts with group_id, name, icon_url)."""
    db.execute(delete(TrophyGroup).where(TrophyGroup.np_communication_id == np_id))
    seen: set[str] = set()
    for group in groups:
        group_id = str(group["group_id"])[:20]
        if group_id in seen:
            continue
        seen.add(group_id)
        db.add(
            TrophyGroup(
                np_communication_id=np_id,
                group_id=group_id,
                name=(group.get("name") or None) and str(group["name"])[:500],
                icon_url=https_url(group.get("icon_url")),
            )
        )
    db.flush()


def delete_item(db: Session, profile_id: int, store: str, item_key: str) -> None:
    db.execute(
        delete(Achievement).where(
            Achievement.profile_id == profile_id, Achievement.store == store, Achievement.item_key == item_key
        )
    )


# ---------------------------------------------------------------------------------------------------
# read models


def achievement_out(row: Achievement, *, reveal: bool = False) -> dict[str, Any]:
    """A hidden achievement that is still locked shows no name, description or icon unless revealed."""
    masked = row.hidden and not row.earned and not reveal
    return {
        "id": row.achievement_id,
        "name": HIDDEN_NAME if masked else row.name,
        "description": None if masked else row.description,
        "icon_url": None if masked else icon_url(row.icon_url),
        "icon_locked_url": None if masked else icon_url(row.icon_locked_url),
        "hidden": bool(row.hidden),
        "earned": bool(row.earned),
        "earned_at": iso_utc(row.earned_at),
        "rarity": row.rarity,
        "trophy_type": row.trophy_type,
        "group": row.group_id,
    }


def sort_key(row: Achievement) -> tuple:
    """Earned first, newest unlock first; then locked, most common (highest rarity percent) first."""
    if row.earned:
        when = aware(row.earned_at)
        return (0, -when.timestamp() if when else float("inf"), row.name.casefold())
    return (1, -(row.rarity if row.rarity is not None else -1.0), row.name.casefold())


def summary_of(rows: list[Achievement]) -> dict[str, Any]:
    earned = sum(1 for row in rows if row.earned)
    out: dict[str, Any] = {
        "total": len(rows),
        "earned": earned,
        "locked": len(rows) - earned,
        "percent": earned * 100 // len(rows) if rows else 0,
    }
    if any(row.trophy_type for row in rows):
        out["by_type"] = {
            kind: {
                "earned": sum(1 for r in rows if r.trophy_type == kind and r.earned),
                "total": sum(1 for r in rows if r.trophy_type == kind),
            }
            for kind in TROPHY_TYPES
        }
    return out


def groups_of(db: Session, np_id: str, rows: list[Achievement]) -> list[dict[str, Any]]:
    """The trophy groups of one list with their progress: "default" first, then the DLC packs in id order.

    A group without a stored name is "Base game" or "DLC n" (n counting the packs, from 1).
    """
    stored = {g.group_id: g for g in db.scalars(select(TrophyGroup).where(TrophyGroup.np_communication_id == np_id))}
    ids = sorted({row.group_id or "default" for row in rows}, key=lambda g: (g != "default", g))
    out = []
    pack = 0
    for group_id in ids:
        if group_id != "default":
            pack += 1
        known = stored.get(group_id)
        members = [r for r in rows if (r.group_id or "default") == group_id]
        earned = sum(1 for r in members if r.earned)
        out.append(
            {
                "id": group_id,
                "name": (known and known.name) or ("Base game" if group_id == "default" else f"DLC {pack}"),
                "icon_url": https_url(known.icon_url) if known else None,
                "earned": earned,
                "total": len(members),
                "complete": earned == len(members),
            }
        )
    return out


def status_of(store: str, total: int, earned: int, platinum_earned: bool) -> str | None:
    """ "complete", "platinum", "mastered" or None for one list; `complete` wins over `platinum`."""
    if store == "psn" and platinum_earned:
        return "complete" if earned == total else "platinum"
    if total > 0 and earned == total:
        return "mastered"
    return None


def game_achievements(db: Session, profile_id: int, igdb_id: int, *, reveal: bool = False) -> dict[str, Any]:
    """Achievements of one game, per store list (a PS4/PS5 pair gives two lists)."""
    items: dict[tuple[str, str], str] = {}
    for item in db.scalars(
        select(SteamLibraryItem).where(SteamLibraryItem.profile_id == profile_id, SteamLibraryItem.igdb_id == igdb_id)
    ):
        items[("steam", item.app_id)] = item.source_title
    for item in db.scalars(
        select(PSNLibraryItem).where(PSNLibraryItem.profile_id == profile_id, PSNLibraryItem.igdb_id == igdb_id)
    ):
        items[("psn", item.title_id)] = item.source_title
    for item in db.scalars(
        select(XboxLibraryItem).where(XboxLibraryItem.profile_id == profile_id, XboxLibraryItem.igdb_id == igdb_id)
    ):
        items[("xbox", item.title_id)] = item.source_title
    grouped: dict[tuple[str, str, str], list[Achievement]] = {}
    for store, item_key in items:
        for row in db.scalars(
            select(Achievement).where(
                Achievement.profile_id == profile_id, Achievement.store == store, Achievement.item_key == item_key
            )
        ):
            grouped.setdefault((store, item_key, row.game_key), []).append(row)
    stores = []
    for (store, item_key, game_key), rows in sorted(grouped.items()):
        rows.sort(key=sort_key)
        summary = summary_of(rows)
        platinum = any(row.trophy_type == "platinum" and row.earned for row in rows)
        stores.append(
            {
                "store": store,
                "item_key": item_key,
                "game_key": game_key,
                "title": items[(store, item_key)],
                "summary": summary,
                "completion": status_of(store, summary["total"], summary["earned"], platinum),
                "groups": groups_of(db, game_key, rows) if store == "psn" else [],
                "achievements": [achievement_out(row, reveal=reveal) for row in rows],
            }
        )
    # Imported here: completion.py builds on this module.
    from .completion import no_achievement_games

    # True when the game counts as platinumed without achievements (a store said it has none, no store has a list).
    none = igdb_id in no_achievement_games(db, profile_id, {igdb_id}, include_hidden=True)
    return {"igdb_id": igdb_id, "no_achievements": none, "stores": stores}


def library_achievements(profile_id: int, include_hidden: bool = False):
    """(Achievement, igdb_id) for achievements of store items matched to a game in the library, a select to
    extend. Games the profile removed from its library, and hidden ones unless `include_hidden`, are left out."""
    steam, psn, xbox = SteamLibraryItem, PSNLibraryItem, XboxLibraryItem
    matched = func.coalesce(steam.igdb_id, psn.igdb_id, xbox.igdb_id)
    return (
        select(Achievement, matched.label("igdb_id"))
        .outerjoin(
            steam,
            and_(
                Achievement.store == "steam",
                steam.profile_id == Achievement.profile_id,
                steam.app_id == Achievement.item_key,
            ),
        )
        .outerjoin(
            psn,
            and_(
                Achievement.store == "psn",
                psn.profile_id == Achievement.profile_id,
                psn.title_id == Achievement.item_key,
            ),
        )
        .outerjoin(
            xbox,
            and_(
                Achievement.store == "xbox",
                xbox.profile_id == Achievement.profile_id,
                xbox.title_id == Achievement.item_key,
            ),
        )
        .where(
            Achievement.profile_id == profile_id,
            matched.is_not(None),
            matched.not_in(dismissed_igdb_ids(profile_id) if include_hidden else excluded_igdb_ids(profile_id)),
        )
    )


def _unlock_out(row: Achievement, game: Any) -> dict[str, Any]:
    return {
        "igdb_id": game.igdb_id,
        "game_name": game.name,
        "cover_url": https_url(game.cover_url),
        "store": row.store,
        "game_key": row.game_key,
        "id": row.achievement_id,
        "name": row.name,
        "description": row.description,
        "icon_url": icon_url(row.icon_url),
        "trophy_type": row.trophy_type,
        "earned_at": iso_utc(row.earned_at),
        "rarity": row.rarity,
    }


def recent_unlocks(db: Session, profile_id: int, limit: int) -> list[dict[str, Any]]:
    query = (
        library_achievements(profile_id)
        .where(Achievement.earned.is_(True), Achievement.earned_at.is_not(None))
        .order_by(Achievement.earned_at.desc(), Achievement.id.desc())
        .limit(max(1, min(limit, MAX_RECENT)))
    )
    pairs = db.execute(query).all()
    games = {g.igdb_id: g for g in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_({p[1] for p in pairs})))}
    return [_unlock_out(row, games[igdb_id]) for row, igdb_id in pairs if igdb_id in games]


def stats_summary(db: Session, profile_id: int, now: datetime | None = None) -> dict[str, Any]:
    """Totals, unlocks per month for the last 12 months (UTC, oldest first) and the five rarest unlocks."""
    now = now or utcnow()
    months = []
    year, month = now.year, now.month
    for _ in range(12):
        months.append((year, month))
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    months.reverse()
    since = datetime(months[0][0], months[0][1], 1, tzinfo=timezone.utc)
    base = library_achievements(profile_id).subquery()
    total, unlocked = db.execute(
        select(func.count(), func.coalesce(func.sum(case((base.c.earned.is_(True), 1), else_=0)), 0)).select_from(base)
    ).one()
    counts = dict.fromkeys(months, 0)
    for (when,) in db.execute(select(base.c.earned_at).where(base.c.earned.is_(True), base.c.earned_at >= since)):
        when = aware(when)
        if (when.year, when.month) in counts:
            counts[(when.year, when.month)] += 1
    rare_rows = db.execute(
        library_achievements(profile_id)
        .where(Achievement.earned.is_(True), Achievement.rarity.is_not(None))
        .order_by(Achievement.rarity, Achievement.earned_at.desc().nulls_last(), Achievement.id)
        .limit(5)
    ).all()
    games = {g.igdb_id: g for g in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_({p[1] for p in rare_rows})))}
    return {
        "total": int(total),
        "unlocked": int(unlocked),
        "by_month": [{"month": f"{y:04d}-{m:02d}", "count": counts[(y, m)]} for y, m in months],
        "rarest": [_unlock_out(row, games[igdb_id]) for row, igdb_id in rare_rows if igdb_id in games],
    }


def export_by_item(db: Session, profile_id: int) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Every achievement of the profile for the JSON export, by (store, item key). Hidden ones are not masked."""
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    rows = db.scalars(
        select(Achievement).where(Achievement.profile_id == profile_id).order_by(Achievement.game_key, Achievement.id)
    )
    for row in rows:
        entry = achievement_out(row, reveal=True)
        entry["list"] = row.game_key
        out.setdefault((row.store, row.item_key), []).append(entry)
    return out
