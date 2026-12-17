"""Play together: what a group of people on this server could play. Everyone on the server counts as a friend.

Ranking (highest score first; games every selected person finished go last):
  100 if everyone owns it, +10 per owner, +3 per person who only wishlisted it,
  +15 if it is known to be multiplayer (only with two or more people selected).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import BoardCard, BoardColumn, IGDBGame, Profile, User
from .stores import STORES
from .util import https_url

MAX_PEOPLE = 20
MAX_GAMES = 100
WISHLIST = "wishlist"
FINISHED = {"finished", "completed"}
PASSED = {"gave up", "not gonna bother"}
ALL_OWN_SCORE, OWNER_SCORE, WISHLIST_SCORE, MULTIPLAYER_SCORE = 100, 10, 3, 15
MODE_LABELS = {1: "Single player", 2: "Multiplayer", 3: "Co-op", 4: "Split screen", 5: "MMO", 6: "Battle royale"}
MULTIPLAYER_MODES = {2, 3, 4, 5, 6}


def people_of(db: Session, caller: Profile) -> list[dict[str, Any]]:
    query = select(Profile.id, User.display_name, User.avatar_url).outerjoin(User, Profile.user_id == User.id)
    rows = db.execute(query)
    people = [
        {"id": pid, "name": name or "Me", "avatar_url": https_url(avatar), "me": pid == caller.id}
        for pid, name, avatar in rows
    ]
    return sorted(people, key=lambda p: (not p["me"], p["name"].casefold(), p["id"]))


def _mode_ids(raw: Any) -> list[int] | None:
    """The IGDB game modes of a stored record (ids, or objects with an id), None when IGDB sent none."""
    if not isinstance(raw, list):
        return None
    ids = [m.get("id") if isinstance(m, dict) else m for m in raw]
    return [i for i in ids if isinstance(i, int)]


def _modes_out(mode_ids: list[int] | None) -> dict[str, Any]:
    if mode_ids is None:
        return {"modes": None, "multiplayer": None}
    return {
        "modes": [MODE_LABELS[i] for i in mode_ids if i in MODE_LABELS],
        "multiplayer": any(i in MULTIPLAYER_MODES for i in mode_ids),
    }


def _store_rows(db: Session, profile_ids: list[int]) -> dict[tuple[int, int], dict[str, Any]]:
    """Per (profile, igdb id): the stores that hold the game and the most playtime in minutes."""
    found: dict[tuple[int, int], dict[str, Any]] = {}
    for store in STORES:
        playtime = getattr(store.model, "playtime_forever", None)
        columns = [store.model.profile_id, store.model.igdb_id] + ([playtime] if playtime is not None else [])
        query = select(*columns).where(store.model.profile_id.in_(profile_ids), store.model.igdb_id.is_not(None))
        for row in db.execute(query):
            entry = found.setdefault((row[0], row[1]), {"stores": set(), "playtime": None})
            entry["stores"].add(store.label)
            if playtime is not None and row[2] is not None:
                entry["playtime"] = max(entry["playtime"] or 0, row[2])
    return found


def _reason(game: dict[str, Any], names: dict[int, str], total: int) -> str:
    owners = [p for p in game["people"] if p["status"] == "owned"]
    wishlisters = [p for p in game["people"] if p["status"] == "wishlisted"]
    if total == 1:
        parts = ["Owned" if owners else "Wishlisted"]
    elif len(owners) == total:
        parts = [f"All {total} own it"]
    else:
        parts = [f"{len(owners)} of {total} own" if owners else "Nobody owns it"]
    if wishlisters and total > 1:
        who = ", ".join(names[p["id"]] for p in wishlisters) if len(wishlisters) <= 2 else f"{len(wishlisters)} people"
        parts.append(f"{who} wishlisted")
    if game["modes"]:
        parts.append("Co-op" if "Co-op" in game["modes"] else "Multiplayer" if game["multiplayer"] else "Single player")
    if game["all_finished"]:
        parts.append("Finished by everyone" if total > 1 else "Finished")
    return " · ".join(parts)


def _score(game: dict[str, Any], total: int) -> int:
    owners = sum(p["status"] == "owned" for p in game["people"])
    wishlisters = len(game["people"]) - owners
    score = OWNER_SCORE * owners + WISHLIST_SCORE * wishlisters
    if owners == total:
        score += ALL_OWN_SCORE
    if total > 1 and game["multiplayer"]:
        score += MULTIPLAYER_SCORE
    return score


def together(db: Session, caller: Profile, people_ids: list[int], multiplayer_only: bool) -> dict[str, Any]:
    everyone = {p["id"]: p for p in people_of(db, caller)}
    selected = list(dict.fromkeys(i for i in people_ids if i in everyone))[:MAX_PEOPLE] or [caller.id]
    names = {i: "You" if everyone[i]["me"] else everyone[i]["name"] for i in selected}
    stores = _store_rows(db, selected)

    cards = db.execute(
        select(
            BoardCard.profile_id,
            BoardCard.igdb_id,
            BoardCard.finish_date,
            BoardColumn.name,
            IGDBGame.name,
            IGDBGame.cover_url,
            IGDBGame.raw_data["game_modes"],
        )
        .join(BoardColumn, BoardCard.column_id == BoardColumn.id)
        .join(IGDBGame, BoardCard.igdb_id == IGDBGame.igdb_id)
        .where(BoardCard.profile_id.in_(selected), BoardCard.hidden.is_(False))
    ).all()

    games: dict[int, dict[str, Any]] = {}
    for profile_id, igdb_id, finish_date, column_name, title, cover_url, game_modes in cards:
        status = column_name.casefold()
        held = stores.get((profile_id, igdb_id))
        if status in PASSED:
            continue
        game = games.setdefault(
            igdb_id,
            {
                "igdb_id": igdb_id,
                "title": title,
                "cover_url": https_url(cover_url),
                **_modes_out(_mode_ids(game_modes)),
                "platforms": set(),
                "people": [],
            },
        )
        owned = held is not None or status != WISHLIST
        if held:
            game["platforms"] |= held["stores"]
        game["people"].append(
            {
                "id": profile_id,
                "status": "owned" if owned else "wishlisted",
                "playtime_minutes": held["playtime"] if held else None,
                "finished": finish_date is not None or status in FINISHED,
            }
        )

    out = []
    for game in games.values():
        if multiplayer_only and not game["multiplayer"]:
            continue
        game["platforms"] = sorted(game["platforms"])
        game["people"].sort(key=lambda p: selected.index(p["id"]))
        game["score"] = _score(game, len(selected))
        game["all_finished"] = len(game["people"]) == len(selected) and all(p["finished"] for p in game["people"])
        game["reason"] = _reason(game, names, len(selected))
        out.append(game)
    out.sort(key=lambda g: (g["all_finished"], -g["score"], g["title"].casefold()))
    return {"people": selected, "games": out[:MAX_GAMES], "total": len(out)}
