from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from . import activity
from .achievements import all_earned, aware, delete_item, replace_achievements
from .board import column_by_name, ensure_card, is_dlc
from .config import get_settings
from .database import upsert
from .igdb import (
    EXTERNAL_STEAM,
    IGDBError,
    games_for_store_ids,
)
from .integrations import credentials_for
from .matching import match_exact_title, match_ids_phase, match_titles_phase
from .models import (
    BoardCard,
    IGDBGame,
    SteamAppSchema,
    SteamLibraryItem,
    SteamWishlistItem,
    utcnow,
)
from .runs import (
    Phase,
    StepContext,
    SyncSpec,
    among,
    count_rows,
    count_rows_phase,
    planned_phase,
    progress_stage,
    remove_absent_phase,
    unmatched_games,
)
from .util import from_timestamp, steam_image_url

logger = logging.getLogger(__name__)


class SteamError(RuntimeError):
    pass


def _steam_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    try:
        response = httpx.get(f"{settings.steam_api_url}/{path}", params=params, timeout=45)
    except httpx.HTTPError as exc:
        raise SteamError("Could not reach Steam Web API") from exc
    if response.status_code != 200:
        raise SteamError(f"Steam Web API returned HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise SteamError("Steam Web API returned invalid JSON") from exc


# Games checked for achievements per sync. The rest are picked up by the next sync, most recently played first.
ACHIEVEMENT_CALL_LIMIT = 750
# Steam answers this when a game has no achievements (HTTP 400); anything else on a 400 is a real problem.
NO_STATS = "no stats"
PRIVATE_HINTS = ("not public", "private")


def fetch_player_achievements(creds: dict[str, str], app_id: str) -> list[dict[str, Any]] | None:
    """The player's achievements for one game ({apiname, achieved, unlocktime, ...}).

    `[]` is Steam's definitive "this app has no achievements": "Requested app has no stats", or a successful
    answer without any. None is an answer that says nothing either way (a bare HTTP 400). Raises SteamError when
    Steam refuses (private data, rate limit, network, bad response), which is never a "none".
    """
    params = {"key": creds["api_key"], "steamid": creds["steam_id"], "appid": app_id, "format": "json"}
    try:
        response = httpx.get(
            f"{get_settings().steam_api_url}/ISteamUserStats/GetPlayerAchievements/v0001/", params=params, timeout=20
        )
    except httpx.HTTPError as exc:
        raise SteamError("Could not reach Steam Web API") from exc
    try:
        stats = response.json().get("playerstats") or {}
    except (ValueError, AttributeError):
        stats = {}
    message = str(stats.get("error") or "").casefold()
    if any(hint in message for hint in PRIVATE_HINTS) or response.status_code in (401, 403):
        raise SteamError("Steam achievement data is private; set your game details to public")
    if response.status_code == 429:
        raise SteamError("Steam rate-limited the achievement requests")
    if NO_STATS in message:
        return []
    if response.status_code == 400 and not message:
        return None
    if response.status_code != 200 or stats.get("success") is False:
        raise SteamError(f"Steam Web API returned HTTP {response.status_code} for achievements")
    achievements = stats.get("achievements")
    if not isinstance(achievements, list) or not achievements:
        return []
    return [item for item in achievements if isinstance(item, dict) and item.get("apiname")]


def summarize_achievements(achievements: list[dict[str, Any]] | None) -> tuple[int, int, datetime | None] | None:
    """(earned, total, last unlock) of a player's achievement list, or None when there are none."""
    if not achievements:
        return None
    unlocked = [item.get("unlocktime") for item in achievements if item.get("achieved") == 1]
    times = [int(t) for t in unlocked if isinstance(t, int) and t > 0]
    last = from_timestamp(max(times)) if times else None
    return sum(1 for item in achievements if item.get("achieved") == 1), len(achievements), last


# Definitions (names, descriptions, icons, global percentages) are the same for everyone, so they are cached
# per app and shared by all profiles; they only change when a developer updates the game. They are fetched again
# when older than SCHEMA_TTL the next time one of the profile's games is checked.
SCHEMA_TTL = timedelta(days=30)
# A failed fetch is stored as an empty list, which counts as stale after this long.
SCHEMA_RETRY = timedelta(days=1)
# Apps whose definitions are fetched per sync (two requests each); the rest keep to the next sync.
SCHEMA_CALL_LIMIT = 300


def fetch_schema(creds: dict[str, str], app_id: str) -> list[dict[str, Any]]:
    """The app's achievement definitions with global unlock percentages. Raises SteamError.

    GetSchemaForGame needs the key; the percentages are public and optional (a failure leaves rarity empty).
    """
    body = _steam_get(
        "ISteamUserStats/GetSchemaForGame/v2/", {"key": creds["api_key"], "appid": app_id, "l": "english"}
    )
    stats = (body.get("game") or {}).get("availableGameStats") or {}
    definitions = stats.get("achievements") if isinstance(stats, dict) else None
    if not isinstance(definitions, list):
        definitions = []
    percents: dict[str, float] = {}
    try:
        reply = _steam_get(
            "ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/", {"gameid": app_id, "format": "json"}
        )
        for item in (reply.get("achievementpercentages") or {}).get("achievements") or []:
            try:
                percents[str(item["name"])] = round(float(item["percent"]), 1)
            except (KeyError, TypeError, ValueError):
                continue
    except SteamError as exc:
        logger.warning("Steam global achievement percentages for app %s skipped: %s", app_id, exc)
    return [
        {
            "api_name": str(item["name"]),
            "name": str(item.get("displayName") or item["name"]),
            "description": str(item.get("description") or "") or None,
            "icon_url": steam_image_url(item.get("icon") or None),
            "icon_locked_url": steam_image_url(item.get("icongray") or None),
            "hidden": bool(item.get("hidden")),
            "percent": percents.get(str(item["name"])),
        }
        for item in definitions
        if isinstance(item, dict) and item.get("name")
    ]


def _schema_due(cached: SteamAppSchema | None) -> bool:
    """True when an app's definitions are missing, or older than SCHEMA_TTL (SCHEMA_RETRY for an empty,
    failed one)."""
    if cached is None:
        return True
    return utcnow() - aware(cached.fetched_at) > (SCHEMA_TTL if cached.achievements else SCHEMA_RETRY)


def _definitions(
    db: Session, creds: dict[str, str], app_id: str, fetched: list[str], counts: dict[str, int]
) -> list[dict[str, Any]]:
    """The app's cached definitions, fetched first when due and under the per-sync cap (`fetched` holds the apps
    fetched so far). A failed fetch is stored as an empty row, so the app is asked again after SCHEMA_RETRY.
    Returns [] when there are no usable definitions."""
    cached = db.get(SteamAppSchema, app_id, populate_existing=True)
    if _schema_due(cached) and len(fetched) < SCHEMA_CALL_LIMIT:
        fetched.append(app_id)
        try:
            definitions = fetch_schema(creds, app_id)
            if not definitions:
                raise SteamError("Steam returned no achievement definitions")
        except SteamError as exc:
            counts["achievement_details_failed"] += 1
            logger.warning("Steam achievement definitions for app %s skipped: %s", app_id, exc)
            definitions = []
        # Another profile's sync can insert the same app at the same moment: upsert.
        row = {"app_id": app_id, "achievements": definitions, "fetched_at": utcnow()}
        upsert(db, SteamAppSchema, row, "app_id")
        return definitions
    return (cached.achievements or []) if cached else []


def _store_details(
    db: Session,
    profile_id: int,
    creds: dict[str, str],
    row: SteamLibraryItem,
    player: list[dict[str, Any]],
    fetched: list[str],
    counts: dict[str, int],
) -> bool:
    """Write the per-achievement rows of one game. False when there are no definitions to show them with."""
    definitions = _definitions(db, creds, row.app_id, fetched, counts)
    if not definitions:
        return False
    by_name = {item["api_name"]: item for item in definitions}
    items = []
    for entry in player:
        definition = by_name.get(str(entry["apiname"]), {})
        unlocked = entry.get("achieved") == 1
        stamp = entry.get("unlocktime")
        items.append(
            {
                "achievement_id": entry["apiname"],
                "name": definition.get("name") or entry.get("name") or entry["apiname"],
                "description": definition.get("description") or entry.get("description"),
                "icon_url": definition.get("icon_url"),
                "icon_locked_url": definition.get("icon_locked_url"),
                "hidden": definition.get("hidden", False),
                "earned": unlocked,
                "earned_at": from_timestamp(stamp) if unlocked else None,
                "rarity": definition.get("percent"),
            }
        )
    replace_achievements(db, profile_id, "steam", row.app_id, row.app_id, items)
    return True


def _plan_achievements(ctx: StepContext) -> list[Any]:
    """The played games whose playtime changed since the last check, most recently played first, as [number, app_id]."""
    app_ids = ctx.db.scalars(
        select(SteamLibraryItem.app_id)
        .where(
            SteamLibraryItem.profile_id == ctx.profile_id,
            SteamLibraryItem.app_type != "other",
            SteamLibraryItem.playtime_forever > 0,
            or_(
                SteamLibraryItem.achievements_playtime.is_(None),
                SteamLibraryItem.achievements_playtime != SteamLibraryItem.playtime_forever,
            ),
        )
        .order_by(SteamLibraryItem.last_played_at.desc().nulls_last(), SteamLibraryItem.app_id)
        .limit(ACHIEVEMENT_CALL_LIMIT)
    ).all()
    return [[number, app_id] for number, app_id in enumerate(app_ids)]


def _read_achievements(ctx: StepContext, planned: list[Any]) -> None:
    """Fetch the achievements of one game. A game that cannot be read keeps its old values and is not asked about again
    until its playtime changes, so the same failing games at the top of the order cannot use up every sync. A
    "private" answer, or three failures in a row, ends the pass (`data["achievements_stopped"]`); the games of that
    failure streak are retried by the next sync instead."""
    db, data, counts = ctx.db, ctx.data, ctx.counts
    if data.get("achievements_stopped"):
        return
    app_id = planned[1]
    row = db.get(SteamLibraryItem, (ctx.profile_id, app_id))
    if row is None:
        return
    fetched = data.setdefault("schema_apps", [])  # apps whose definitions were requested during this sync
    # Without definitions to show (and none to be fetched now) the player's list would be fetched for nothing;
    # the game stays queued for a sync where its definitions can be fetched.
    cached = db.get(SteamAppSchema, app_id, populate_existing=True)
    if not (cached and cached.achievements) and not (_schema_due(cached) and len(fetched) < SCHEMA_CALL_LIMIT):
        return
    creds = credentials_for(db, ctx.profile_id, "steam")
    previous = data.setdefault("original_markers", {}).setdefault(app_id, row.achievements_playtime)
    try:
        player = fetch_player_achievements(creds, app_id)
    except SteamError as exc:
        counts["achievements_failed"] += 1
        logger.warning("Steam achievements for app %s skipped: %s", app_id, exc)
        row.achievements_playtime = row.playtime_forever  # skip until the playtime changes
        streak = data.setdefault("failure_streak", [])  # consecutive failures, with the marker to restore
        streak.append([app_id, previous])
        if "private" in str(exc) or len(streak) >= 3:
            for failed_id, marker in streak:
                db.get(SteamLibraryItem, (ctx.profile_id, failed_id)).achievements_playtime = marker
            data["achievements_stopped"] = str(exc)
        db.commit()
        return
    data["failure_streak"] = []
    row.achievements_earned, row.achievements_total, row.last_achievement_at = summarize_achievements(player) or (
        None,
        None,
        None,
    )
    if player:
        row.no_achievements = False
        detailed = _store_details(db, ctx.profile_id, creds, row, player, fetched, counts)
    else:
        delete_item(db, ctx.profile_id, "steam", app_id)
        if player is not None:  # `[]`: Steam said the app has none (never set by a failure or an unclear answer)
            row.no_achievements = True
        detailed = True
    # Without the definitions the game is looked at again by the next sync instead of waiting for playtime.
    row.achievements_playtime = row.playtime_forever if detailed else previous
    counts["achievements_checked"] += 1
    db.commit()


_ACHIEVEMENT_READING = planned_phase("achievements", "Reading achievements", _plan_achievements, _read_achievements)


def _read_achievements_phase(ctx: StepContext) -> bool:
    if not _ACHIEVEMENT_READING.fn(ctx):
        return False
    reason = ctx.data.pop("achievements_stopped", None)
    for name in ("failure_streak", "schema_apps", "original_markers"):
        ctx.data.pop(name, None)
    if reason:
        ctx.skipped.append({"source": "achievements", "error": reason})
    elif ctx.counts["achievement_details_failed"]:
        ctx.skipped.append(
            {"source": "achievement details", "error": "Steam did not return some achievement names and icons"}
        )
    return True


def fetch_wishlist(creds: dict[str, Any]) -> list[dict[str, Any]]:
    """The wishlist as Steam lists it ({appid, priority, date_added}), one entry per app. Raises SteamError.

    The key is optional for this endpoint (a public wishlist needs none) but is sent when there is one.
    """
    params: dict[str, Any] = {"steamid": creds["steam_id"]}
    if creds.get("api_key"):
        params["key"] = creds["api_key"]
    try:
        body = _steam_get("IWishlistService/GetWishlist/v1/", params)
    except SteamError as exc:
        raise SteamError(f"{exc}; check that your Steam profile and its wishlist are public") from exc
    result = body.get("response") if isinstance(body, dict) else None
    items = result.get("items") if isinstance(result, dict) else None
    if items is None and isinstance(result, dict):
        items = []  # Steam answers with an empty object for an empty wishlist
    if not isinstance(items, list):
        raise SteamError("Steam returned no usable wishlist")
    unique: dict[str, dict[str, Any]] = {}
    for item in items:
        if isinstance(item, dict) and str(item.get("appid") or "").strip():
            unique.setdefault(str(item["appid"]).strip(), item)
    return list(unique.values())


def _store_wishlist(ctx: StepContext) -> bool:
    """Store the Steam wishlist and match it. Games that cannot be matched to IGDB are only counted (they are not
    owned, so they are not "unmatched titles"). A Steam or IGDB error is recorded as a skipped source."""
    creds = credentials_for(ctx.db, ctx.profile_id, "steam")
    ctx.data["wishlist_todo"] = []
    if not creds.get("import_wishlist", True):
        return True
    try:
        ctx.data["wishlist_todo"] = _match_wishlist(ctx, creds)
    except (SteamError, IGDBError) as exc:
        ctx.db.rollback()
        logger.warning("Steam wishlist skipped: %s", exc)
        ctx.skipped.append({"source": "wishlist", "error": str(exc)})
    return True


def _match_wishlist(ctx: StepContext, creds: dict[str, Any]) -> list[Any]:
    """Store the wishlist and match it by store id. Returns the games still to get a card, as [number, igdb_id].

    A game already in the library stays wherever it is, and a game that leaves the wishlist keeps its card."""
    db, profile_id, counts = ctx.db, ctx.profile_id, ctx.counts
    owned_app_ids = set(ctx.data["present"])
    items = [item for item in fetch_wishlist(creds) if str(item["appid"]).strip() not in owned_app_ids]
    now = utcnow()
    existing = {
        row.app_id: row
        for row in db.scalars(select(SteamWishlistItem).where(SteamWishlistItem.profile_id == profile_id)).all()
    }
    current: set[str] = set()
    for item in items:
        app_id = str(item["appid"]).strip()
        current.add(app_id)
        row = existing.get(app_id)
        if row is None:
            row = existing[app_id] = SteamWishlistItem(profile_id=profile_id, app_id=app_id, first_seen_at=now)
            db.add(row)
        priority = item.get("priority")
        row.priority = priority if isinstance(priority, int) and not isinstance(priority, bool) else None
        row.date_added = from_timestamp(item.get("date_added"))
        row.last_seen_at = now
    for app_id in set(existing) - current:  # the response is complete, so these left the wishlist
        db.delete(existing.pop(app_id))
    db.commit()

    pending = sorted(app_id for app_id, row in existing.items() if row.igdb_id is None)
    if pending:
        for app_id, game in games_for_store_ids(db, pending, EXTERNAL_STEAM).items():
            existing[app_id].igdb_id = game.igdb_id
        db.commit()

    matched = [row for _, row in sorted(existing.items()) if row.igdb_id is not None]
    in_library = set(
        db.scalars(
            select(BoardCard.igdb_id).where(
                BoardCard.profile_id == profile_id, BoardCard.igdb_id.in_([row.igdb_id for row in matched])
            )
        ).all()
    )
    seen: set[int] = set()
    wishlist_added: list[int] = []
    wishlist_in_library = 0
    for row in matched:
        game = db.get(IGDBGame, row.igdb_id)
        if game is None or row.igdb_id in seen or is_dlc(game):
            continue
        seen.add(row.igdb_id)
        if row.igdb_id in in_library:
            wishlist_in_library += 1
        else:
            wishlist_added.append(row.igdb_id)
    # Reported only once the wishlist is stored and matched, so a failure leaves no half-filled figures.
    counts.update(
        wishlist_items=len(current),
        wishlist_matched=len(matched),
        wishlist_unmatched=len(existing) - len(matched),
        wishlist_in_library=wishlist_in_library,
        wishlist_added=0,
    )
    if column_by_name(db, profile_id, "Wishlist") is None and len(matched) > wishlist_in_library:
        ctx.skipped.append(
            {"source": "wishlist", "error": "No status is named Wishlist, so no wishlist games were added"}
        )
    return [[number, igdb_id] for number, igdb_id in enumerate(wishlist_added)]


def _add_wishlist_card(ctx: StepContext, planned: list[Any]) -> None:
    column = column_by_name(ctx.db, ctx.profile_id, "Wishlist")
    game = ctx.db.get(IGDBGame, planned[1])
    if column is None or game is None:
        return
    if ensure_card(ctx.db, ctx.profile_id, game, column_id=column.id) is not None:  # None: removed by the user
        ctx.counts["wishlist_added"] += 1
    ctx.db.commit()


def test_connection(db: Session, profile_id: int) -> dict[str, Any]:
    creds = credentials_for(db, profile_id, "steam")
    if not creds.get("api_key") or not creds.get("steam_id"):
        raise SteamError("Link Steam on the Account page first; the server also needs STEAM_API_KEY")
    body = _steam_get(
        "ISteamUser/GetPlayerSummaries/v0002/",
        {
            "key": creds["api_key"],
            "steamids": creds["steam_id"],
        },
    )
    players = body.get("response", {}).get("players", [])
    if not players:
        raise SteamError("Steam could not find that profile; check the SteamID and profile visibility")
    return {"connected": True, "persona_name": players[0].get("personaname", "Steam user")}


def _fetch_owned(creds: dict[str, str]) -> tuple[list[dict[str, Any]], int]:
    body = _steam_get(
        "IPlayerService/GetOwnedGames/v0001/",
        {
            "key": creds["api_key"],
            "steamid": creds["steam_id"],
            "include_appinfo": "true",
            "include_played_free_games": "true",
            "include_extended_appinfo": "true",
            "format": "json",
        },
    )
    result = body.get("response")
    if not isinstance(result, dict) or not isinstance(result.get("games"), list):
        raise SteamError("Steam returned no complete owned-games list; check profile game-details visibility")
    games = result["games"]
    reported = int(result.get("game_count", len(games)))
    if reported != len(games):
        raise SteamError("Steam returned a partial library; existing data was left unchanged")
    return games, reported


def _initial_app_type(title: str) -> str:
    name = title.casefold()
    technical = (
        r"\bsteamworks common redistributables\b",
        r"\bvisual c\+\+\b",
        r"\bdirectx\b",
        r"\b\.net framework\b",
        r"\bsteam linux runtime\b",
        r"\bproton (?:easyanticheat|battleye) runtime\b",
        r"\bdedicated server\b",
        r"\bserver files\b",
        r"\bsdk\b",
        r"\blauncher\b",
        r"\bworkshop tools?\b",
        r"\bsoundtrack\b",
        r"\bdemo\b",
        r"\bbenchmark\b",
    )
    return "other" if any(re.search(pattern, name) for pattern in technical) else "game"


def _store_source_rows(db: Session, profile_id: int, apps: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    now = utcnow()
    current: dict[str, dict[str, Any]] = {}
    rows: list[SteamLibraryItem] = []
    for app in apps:
        app_id = str(app.get("appid", "")).strip()
        if not app_id:
            continue
        name = str(app.get("name") or f"Steam App {app_id}").strip()[:500]
        current[app_id] = app
        row = db.get(SteamLibraryItem, (profile_id, app_id))
        if row is None:
            # Classified once, on creation: a later sync must not undo the user's "Not a game / hide".
            row = SteamLibraryItem(
                profile_id=profile_id,
                app_id=app_id,
                source_title=name,
                app_type=_initial_app_type(name),
                first_seen_at=now,
            )
            db.add(row)
        row.source_title = name
        row.playtime_forever = app.get("playtime_forever")
        row.playtime_2weeks = app.get("playtime_2weeks")
        row.last_played_at = from_timestamp(app.get("rtime_last_played"))
        row.raw_data = app
        row.last_seen_at = now
        rows.append(row)
    db.flush()
    activity.record_snapshots(
        db, profile_id, "steam", [(row.app_id, row.igdb_id, row.playtime_forever) for row in rows], now
    )
    return current


def _default_column(row: SteamLibraryItem) -> str:
    """A new card of a Steam-owned game goes to Owned, or to Completed with every achievement earned."""
    return "completed" if all_earned(row) else "owned"


def _match_exact_title(db: Session, title: str, _platforms: list[int] | None) -> tuple[IGDBGame | None, str]:
    """Steam matches only a whole title that equals one IGDB name; the rest stays for manual review."""
    game = match_exact_title(db, title)
    return (game, "exact_title") if game else (None, "")


def _fetch_library(ctx: StepContext) -> bool:
    creds = credentials_for(ctx.db, ctx.profile_id, "steam")
    if not creds.get("api_key") or not creds.get("steam_id"):
        raise SteamError("Steam is not linked, or the server has no STEAM_API_KEY")
    apps, reported_count = _fetch_owned(creds)
    progress_stage("Saving library")
    # Only reconcile deletions once the complete response has been validated.
    current = _store_source_rows(ctx.db, ctx.profile_id, apps)
    ctx.db.commit()
    ctx.data["present"] = sorted(current)
    ctx.counts.update(
        steam_items=len(current),
        steam_reported_count=reported_count,
        already_matched=count_rows(
            ctx.db,
            SteamLibraryItem,
            ctx.profile_id,
            SteamLibraryItem.igdb_id.is_not(None),
            among(SteamLibraryItem.app_id, current),
        ),
    )
    return True


SYNC = SyncSpec(
    count_keys=(
        "steam_items",
        "already_matched",
        "matched_by_app_id",
        "matched_by_title",
        "igdb_lookup_errors",
        "unmatched",
        "removed",
        "achievements_checked",
        "achievements_failed",
        "achievement_details_failed",
    ),
    user_errors=(IGDBError, SteamError),
    phases=(
        Phase("fetch", "Reading your library", _fetch_library),
        Phase("achievements", "Reading achievements", _read_achievements_phase),
        match_ids_phase(
            SteamLibraryItem, "app_id", EXTERNAL_STEAM, "steam_app_id", "matched_by_app_id", _default_column
        ),
        match_titles_phase(SteamLibraryItem, "app_id", _default_column, match=_match_exact_title),
        remove_absent_phase(SteamLibraryItem, "app_id", "steam"),
        count_rows_phase(
            SteamLibraryItem,
            {"unmatched": unmatched_games(SteamLibraryItem), "other_items": SteamLibraryItem.app_type == "other"},
        ),
        Phase("wishlist", "Reading your wishlist", _store_wishlist),
        planned_phase(
            "wishlist_cards", "Adding wishlist games", lambda ctx: ctx.data.pop("wishlist_todo"), _add_wishlist_card
        ),
    ),
)
