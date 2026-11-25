from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import and_, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import activity
from .achievements import aware, delete_item, replace_achievements
from .board import column_by_name, ensure_card, is_dlc, link_dlc_parent
from .config import get_settings
from .igdb import (
    IGDBError,
    add_game_by_id,
    get_games_by_ids,
    normalized_title,
    refresh_time_to_beat,
    search_games,
    steam_external_game_map,
    upsert_igdb_games,
)
from .integrations import credentials_for
from .models import (
    Achievement,
    BoardCard,
    IGDBGame,
    SteamAppSchema,
    SteamLibraryItem,
    SteamSchemaFailure,
    SteamWishlistItem,
    SyncRun,
    utcnow,
)
from .runs import claim_run, heartbeat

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
    """The player's achievements for one game ({apiname, achieved, unlocktime, ...}), or None when it has none.

    Raises SteamError when Steam refuses (private data, rate limit, network, bad response).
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
    if NO_STATS in message or (response.status_code == 400 and not message):
        return None
    if response.status_code != 200 or stats.get("success") is False:
        raise SteamError(f"Steam Web API returned HTTP {response.status_code} for achievements")
    achievements = stats.get("achievements")
    if not isinstance(achievements, list) or not achievements:
        return None
    return [item for item in achievements if isinstance(item, dict) and item.get("apiname")]


def summarize_achievements(achievements: list[dict[str, Any]] | None) -> tuple[int, int, datetime | None] | None:
    """(earned, total, last unlock) of a player's achievement list, or None when there are none."""
    if not achievements:
        return None
    unlocked = [item.get("unlocktime") for item in achievements if item.get("achieved") == 1]
    times = [int(t) for t in unlocked if isinstance(t, int) and t > 0]
    last = datetime.fromtimestamp(max(times), timezone.utc) if times else None
    return sum(1 for item in achievements if item.get("achieved") == 1), len(achievements), last


def fetch_achievements(creds: dict[str, str], app_id: str) -> tuple[int, int, datetime | None] | None:
    """(earned, total, last unlock) for one game, or None when it has no achievements."""
    return summarize_achievements(fetch_player_achievements(creds, app_id))


# Definitions (names, descriptions, icons, global percentages) are the same for everyone, so they are cached
# per app and shared by all profiles; they only change when a developer updates the game.
SCHEMA_TTL = timedelta(days=30)
# Apps whose definitions are fetched per sync (two requests each); the rest keep to the next sync.
SCHEMA_CALL_LIMIT = 300
# Apps whose definitions are older than SCHEMA_TTL are refetched per sync even when no playtime changed.
SCHEMA_REFRESH_LIMIT = 50
# After a failed fetch an app is skipped for this long, doubling per consecutive failure up to the maximum.
SCHEMA_RETRY_BASE = timedelta(hours=6)
SCHEMA_RETRY_MAX = timedelta(days=30)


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
            "icon_url": item.get("icon") or None,
            "icon_locked_url": item.get("icongray") or None,
            "hidden": bool(item.get("hidden")),
            "percent": percents.get(str(item["name"])),
        }
        for item in definitions
        if isinstance(item, dict) and item.get("name")
    ]


class _SchemaBudget:
    """Bounds schema requests per sync and stops asking once Steam keeps failing."""

    def __init__(self) -> None:
        self.calls = 0
        self.failures = 0  # consecutive

    @property
    def open(self) -> bool:
        return self.calls < SCHEMA_CALL_LIMIT and self.failures < 3


def _insert_or_get(db: Session, make: Callable[[], Any], get: Callable[[], Any]) -> tuple[Any, bool]:
    """Insert a new row inside a savepoint; when another profile's sync inserted it first, return that row.

    Returns (row, inserted).
    """
    try:
        with db.begin_nested():
            row = make()
            db.add(row)
        return row, True
    except IntegrityError:
        return get(), False


def _save_schema(db: Session, app_id: str, definitions: list[dict[str, Any]]) -> SteamAppSchema:
    cached = db.get(SteamAppSchema, app_id)
    if cached is None:
        cached, inserted = _insert_or_get(
            db,
            lambda: SteamAppSchema(app_id=app_id, achievements=definitions, fetched_at=utcnow()),
            lambda: db.execute(select(SteamAppSchema).where(SteamAppSchema.app_id == app_id)).scalar_one(),
        )
        if inserted:
            return cached
    cached.achievements, cached.fetched_at = definitions, utcnow()
    return cached


def _backed_off(db: Session, app_id: str) -> bool:
    failure = db.get(SteamSchemaFailure, app_id)
    return failure is not None and (aware(failure.retry_at) or utcnow()) > utcnow()


def _record_schema_failure(db: Session, app_id: str) -> None:
    failure = db.get(SteamSchemaFailure, app_id)
    if failure is None:
        failure, inserted = _insert_or_get(
            db,
            lambda: SteamSchemaFailure(app_id=app_id, failures=1, retry_at=utcnow() + SCHEMA_RETRY_BASE),
            lambda: db.execute(select(SteamSchemaFailure).where(SteamSchemaFailure.app_id == app_id)).scalar_one(),
        )
        if inserted:
            return
    failure.failures = (failure.failures or 0) + 1
    failure.retry_at = utcnow() + min(SCHEMA_RETRY_BASE * 2 ** min(failure.failures - 1, 12), SCHEMA_RETRY_MAX)


def _has_schema(db: Session, app_id: str) -> bool:
    cached = db.get(SteamAppSchema, app_id)
    return cached is not None and bool(cached.achievements)


def _fetch_definitions(
    db: Session, creds: dict[str, str], app_id: str, budget: _SchemaBudget, counts: dict[str, int]
) -> list[dict[str, Any]] | None:
    """Fetch and cache one app's definitions, or None after recording a failure (also for an empty answer,
    which cannot be right for a game the player has achievements in, so it is not cached for 30 days)."""
    budget.calls += 1
    try:
        definitions = fetch_schema(creds, app_id)
        if not definitions:
            raise SteamError("Steam returned no achievement definitions")
    except SteamError as exc:
        budget.failures += 1
        counts["achievement_details_failed"] += 1
        logger.warning("Steam achievement definitions for app %s skipped: %s", app_id, exc)
        _record_schema_failure(db, app_id)
        return None
    budget.failures = 0
    failure = db.get(SteamSchemaFailure, app_id)
    if failure is not None:
        db.delete(failure)
    _save_schema(db, app_id, definitions)
    return definitions


def apply_schema(db: Session, app_id: str, definitions: list[dict[str, Any]]) -> None:
    """Copy fresh definitions onto the stored achievements of this app, for every profile."""
    by_name = {item["api_name"]: item for item in definitions}
    for row in db.scalars(select(Achievement).where(Achievement.store == "steam", Achievement.game_key == app_id)):
        definition = by_name.get(row.achievement_id)
        if definition is None:
            continue
        row.name = (definition.get("name") or row.name)[:500]
        row.description = definition.get("description") or None
        row.icon_url = (definition.get("icon_url") or None) and str(definition["icon_url"])[:1000]
        row.icon_locked_url = (definition.get("icon_locked_url") or None) and str(definition["icon_locked_url"])[:1000]
        row.hidden = bool(definition.get("hidden"))
        row.rarity = definition.get("percent")


def _store_details(
    db: Session,
    profile_id: int,
    creds: dict[str, str],
    row: SteamLibraryItem,
    player: list[dict[str, Any]],
    budget: _SchemaBudget,
    counts: dict[str, int],
) -> bool:
    """Write the per-achievement rows of one game. False when the definitions are missing and could not be fetched."""
    cached = db.get(SteamAppSchema, row.app_id)
    usable = cached is not None and bool(cached.achievements)
    fetched_at = aware(cached.fetched_at) if cached else None
    stale = not usable or fetched_at is None or utcnow() - fetched_at > SCHEMA_TTL
    if stale and budget.open and not _backed_off(db, row.app_id):
        definitions = _fetch_definitions(db, creds, row.app_id, budget, counts)
        if definitions is not None:
            if usable:
                apply_schema(db, row.app_id, definitions)  # other profiles show the fresh data too
            cached, usable = db.get(SteamAppSchema, row.app_id), True
    if not usable or cached is None:
        return False
    by_name = {item["api_name"]: item for item in cached.achievements or []}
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
                "earned_at": datetime.fromtimestamp(stamp, timezone.utc)
                if unlocked and isinstance(stamp, int) and stamp > 0
                else None,
                "rarity": definition.get("percent"),
            }
        )
    replace_achievements(db, profile_id, "steam", row.app_id, row.app_id, items)
    return True


def _refresh_stale_schemas(
    db: Session, profile_id: int, creds: dict[str, str], counts: dict[str, int], beat: Callable[[], None]
) -> None:
    """Refetch up to SCHEMA_REFRESH_LIMIT definitions older than the TTL, oldest first.

    Only apps this profile has achievements for are considered (other profiles' syncs cover their own), so
    rarity, names and icons are not frozen for games whose playtime no longer changes. Never raises.
    """
    now = utcnow()
    stale = db.scalars(
        select(SteamAppSchema)
        .where(
            SteamAppSchema.fetched_at < now - SCHEMA_TTL,
            SteamAppSchema.app_id.in_(
                select(Achievement.game_key).where(Achievement.profile_id == profile_id, Achievement.store == "steam")
            ),
            SteamAppSchema.app_id.not_in(select(SteamSchemaFailure.app_id).where(SteamSchemaFailure.retry_at > now)),
        )
        .order_by(SteamAppSchema.fetched_at)
        .limit(SCHEMA_REFRESH_LIMIT)
    ).all()
    budget = _SchemaBudget()
    for cached in stale:
        if not budget.open:
            break
        beat()
        definitions = _fetch_definitions(db, creds, cached.app_id, budget, counts)
        if definitions is not None:
            apply_schema(db, cached.app_id, definitions)
        db.commit()


def _sync_achievements(
    db: Session,
    profile_id: int,
    creds: dict[str, str],
    counts: dict[str, int],
    beat: Callable[[], None] = lambda: None,
) -> str | None:
    """Fetch achievements for played games whose playtime changed since the last check.

    Returns why the rest was skipped (private data, repeated errors), else None. Never raises. A game that
    cannot be read keeps its old values and is not asked about again until its playtime changes, so the same
    failing games at the top of the order cannot use up every sync. When the whole run is cut short because
    Steam says the data is private (for two different games) or keeps failing, those games are retried
    by the next sync instead. An app whose definitions cannot be fetched is remembered with a growing delay
    (6 hours up to 30 days) and skipped meanwhile, so it cannot keep blocking the games behind it.
    """
    now = utcnow()
    backing_off = select(SteamSchemaFailure.app_id).where(SteamSchemaFailure.retry_at > now)
    rows = db.scalars(
        select(SteamLibraryItem)
        .where(
            SteamLibraryItem.profile_id == profile_id,
            SteamLibraryItem.app_type != "other",
            SteamLibraryItem.playtime_forever > 0,
            or_(
                SteamLibraryItem.achievements_playtime.is_(None),
                SteamLibraryItem.achievements_playtime != SteamLibraryItem.playtime_forever,
            ),
            not_(
                and_(
                    SteamLibraryItem.app_id.in_(backing_off),
                    SteamLibraryItem.app_id.not_in(select(SteamAppSchema.app_id)),
                )
            ),
        )
        .order_by(SteamLibraryItem.last_played_at.desc().nulls_last(), SteamLibraryItem.app_id)
        .limit(ACHIEVEMENT_CALL_LIMIT)
    ).all()
    budget = _SchemaBudget()
    streak: list[tuple[SteamLibraryItem, int | None]] = []  # consecutive failures, with the marker to restore
    private: list[tuple[SteamLibraryItem, int | None]] = []

    def give_up(reason: str) -> str:
        for row, previous in streak + private:
            row.achievements_playtime = previous
        db.commit()
        return reason

    for row in rows:
        beat()
        # Without definitions to show (and none to be fetched now) the player's list would be fetched for nothing;
        # the game stays queued for a sync where its definitions can be fetched.
        if (not budget.open or _backed_off(db, row.app_id)) and not _has_schema(db, row.app_id):
            continue
        previous = row.achievements_playtime
        try:
            player = fetch_player_achievements(creds, row.app_id)
        except SteamError as exc:
            counts["achievements_failed"] += 1
            logger.warning("Steam achievements for app %s skipped: %s", row.app_id, exc)
            row.achievements_playtime = row.playtime_forever  # back off until the playtime changes
            streak.append((row, previous))
            if "private" in str(exc):
                private.append((row, previous))
                # One private game may be its own setting; two different ones mean the whole profile.
                if len(private) >= 2:
                    return give_up(str(exc))
            if len(streak) >= 3:
                return give_up(str(exc))
            continue
        streak.clear()
        row.achievements_earned, row.achievements_total, row.last_achievement_at = summarize_achievements(player) or (
            None,
            None,
            None,
        )
        if player:
            detailed = _store_details(db, profile_id, creds, row, player, budget, counts)
        else:
            delete_item(db, profile_id, "steam", row.app_id)
            detailed = True
        # Without the definitions the game is looked at again by the next sync instead of waiting for playtime.
        row.achievements_playtime = row.playtime_forever if detailed else previous
        counts["achievements_checked"] += 1
        db.commit()
    db.commit()
    _refresh_stale_schemas(db, profile_id, creds, counts, beat)
    return None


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


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def sync_wishlist(
    db: Session,
    profile_id: int,
    creds: dict[str, Any],
    owned_app_ids: set[str],
    counts: dict[str, int],
    skipped: list[dict[str, str]],
    beat: Callable[[], None] = lambda: None,
) -> None:
    """Store the Steam wishlist and add its matched games to the profile's Wishlist status.

    A game already in the library stays wherever it is, and a game that leaves the wishlist keeps its card.
    Games that cannot be matched to IGDB are only counted (they are not owned, so they are not "unmatched
    titles"). Raises SteamError or IGDBError; the caller records that as a skipped source.
    """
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
        row.date_added = _timestamp(item.get("date_added"))
        row.last_seen_at = now
    for app_id in set(existing) - current:  # the response is complete, so these left the wishlist
        db.delete(existing.pop(app_id))
    db.commit()
    # Reported only once the whole wishlist step has finished, so a failure leaves no half-filled figures.
    figures = dict(wishlist_items=len(current), wishlist_matched=0, wishlist_in_library=0, wishlist_added=0)

    pending = sorted(app_id for app_id, row in existing.items() if row.igdb_id is None)
    if pending:
        beat()
        direct = steam_external_game_map(db, profile_id, pending)
        igdb_ids = sorted(set(direct.values()))
        records = get_games_by_ids(db, profile_id, igdb_ids) if igdb_ids else []
        saved = upsert_igdb_games(db, records) if records else []
        if saved:
            refresh_time_to_beat(db, profile_id, [game.igdb_id for game in saved])
        known = {game.igdb_id for game in saved}
        for app_id, igdb_id in direct.items():
            if igdb_id in known:
                existing[app_id].igdb_id = igdb_id
        db.commit()

    matched = [row for row in existing.values() if row.igdb_id is not None]
    figures["wishlist_matched"] = len(matched)
    figures["wishlist_unmatched"] = len(existing) - len(matched)
    in_library = set(
        db.scalars(
            select(BoardCard.igdb_id).where(
                BoardCard.profile_id == profile_id, BoardCard.igdb_id.in_([row.igdb_id for row in matched])
            )
        ).all()
    )
    column = column_by_name(db, profile_id, "Wishlist")
    seen: set[int] = set()
    for row in matched:
        game = db.get(IGDBGame, row.igdb_id)
        if game is None or row.igdb_id in seen or is_dlc(game):
            continue
        seen.add(row.igdb_id)
        if row.igdb_id in in_library:
            figures["wishlist_in_library"] += 1
        elif column is not None:
            if ensure_card(db, profile_id, game, column_id=column.id) is not None:  # None: removed by the user
                figures["wishlist_added"] += 1
    db.commit()
    counts.update(figures)
    if column is None and figures["wishlist_matched"] > figures["wishlist_in_library"]:
        skipped.append({"source": "wishlist", "error": "No status is named Wishlist, so no wishlist games were added"})


def test_connection(db: Session, profile_id: int) -> dict[str, Any]:
    creds = credentials_for(db, profile_id, "steam")
    if not creds.get("api_key") or not creds.get("steam_id"):
        raise SteamError("Steam API key and SteamID are required")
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
        name = str(app.get("name") or f"Steam App {app_id}").strip()
        current[app_id] = app
        row = db.get(SteamLibraryItem, (profile_id, app_id))
        if row is None:
            # Classified once, on creation: a later sync must not undo the user's "Not a game / hide".
            row = SteamLibraryItem(
                profile_id=profile_id,
                app_id=app_id,
                source_title=name,
                app_type=_initial_app_type(name),
                raw_data=app,
                first_seen_at=now,
            )
            db.add(row)
        row.source_title = name
        row.playtime_forever = app.get("playtime_forever")
        row.playtime_2weeks = app.get("playtime_2weeks")
        last_played = app.get("rtime_last_played")
        row.last_played_at = datetime.fromtimestamp(last_played, timezone.utc) if last_played else None
        row.raw_data = app
        row.last_seen_at = now
        rows.append(row)
    db.flush()
    activity.record_snapshots(
        db, profile_id, "steam", [(row.app_id, row.igdb_id, row.playtime_forever) for row in rows], now
    )
    return current


def match_exact_title(db: Session, profile_id: int, title: str) -> IGDBGame | None:
    """The single IGDB game whose normalized name equals the title's, or None when there are none or several."""
    if not title:
        return None
    results = search_games(db, profile_id, title, limit=10)
    wanted = normalized_title(title)
    exact = [item for item in results if item.get("id") and normalized_title(str(item.get("name", ""))) == wanted]
    unique = {int(item["id"]): item for item in exact}
    if len(unique) != 1:
        return None
    return add_game_by_id(db, profile_id, next(iter(unique)))


def _match_exact_title(db: Session, profile_id: int, row: SteamLibraryItem) -> IGDBGame | None:
    return match_exact_title(db, profile_id, row.source_title)


def _attach_game(db: Session, profile_id: int, row: SteamLibraryItem, game: IGDBGame, match_method: str) -> None:
    row.igdb_id = game.igdb_id
    row.match_method = match_method
    row.app_type = "dlc" if is_dlc(game) else "game"
    # Steam-owned games land in Owned, or in Completed with every achievement earned. An existing card
    # keeps the user's placement.
    finished = bool(row.achievements_total) and (row.achievements_earned or 0) >= row.achievements_total
    ensure_card(db, profile_id, game, default_column="completed" if finished else "owned", promote_wishlist=True)
    link_dlc_parent(db, game)


def run_sync(db: Session, run_id: int) -> None:
    run = claim_run(db, run_id)
    if not run:
        return
    profile_id = run.profile_id
    beat = heartbeat(db, run_id)
    counts = {
        "steam_items": 0,
        "already_matched": 0,
        "matched_by_app_id": 0,
        "matched_by_title": 0,
        "igdb_lookup_errors": 0,
        "unmatched": 0,
        "removed": 0,
        "achievements_checked": 0,
        "achievements_failed": 0,
        "achievement_details_failed": 0,
    }
    skipped: list[dict[str, str]] = []
    try:
        creds = credentials_for(db, profile_id, "steam")
        if not creds.get("api_key") or not creds.get("steam_id"):
            raise SteamError("Steam credentials are not configured")
        apps, reported_count = _fetch_owned(creds)
        # Only reconcile deletions once the complete response has been validated.
        current = _store_source_rows(db, profile_id, apps)
        counts["steam_items"] = len(current)
        db.commit()

        # Before matching, so a newly matched game with every achievement can go to Completed.
        reason = _sync_achievements(db, profile_id, creds, counts, beat)
        if reason:
            skipped.append({"source": "achievements", "error": reason})
        elif counts["achievement_details_failed"]:
            skipped.append(
                {"source": "achievement details", "error": "Steam did not return some achievement names and icons"}
            )

        existing_rows = {
            row.app_id: row
            for row in db.scalars(select(SteamLibraryItem).where(SteamLibraryItem.profile_id == profile_id)).all()
        }
        app_ids = list(current)
        counts["already_matched"] = sum(
            1 for app_id in app_ids if existing_rows.get(app_id) and existing_rows[app_id].igdb_id is not None
        )
        pending_ids = [
            app_id
            for app_id in app_ids
            if existing_rows.get(app_id)
            and existing_rows[app_id].igdb_id is None
            and existing_rows[app_id].app_type != "other"
        ]
        direct = steam_external_game_map(db, profile_id, pending_ids) if pending_ids else {}
        all_igdb_ids = sorted(set(direct.values()))
        records = get_games_by_ids(db, profile_id, all_igdb_ids) if all_igdb_ids else []
        saved = upsert_igdb_games(db, records) if records else []
        if saved:
            refresh_time_to_beat(db, profile_id, [item.igdb_id for item in saved])
        models_by_id = {item.igdb_id: item for item in saved}
        for app_id, igdb_id in direct.items():
            row = existing_rows.get(app_id)
            game = models_by_id.get(igdb_id)
            if row and game:
                _attach_game(db, profile_id, row, game, "steam_app_id")
                counts["matched_by_app_id"] += 1
        db.commit()

        # Exact normalized-title matching is conservative; ambiguous results remain for manual review.
        for app_id in pending_ids:
            beat()
            row = existing_rows.get(app_id)
            if not row or row.igdb_id or row.app_type == "other":
                continue
            try:
                game = _match_exact_title(db, profile_id, row)
            except IGDBError:
                # Keep the source row for a future retry; don't invalidate an otherwise successful Steam fetch.
                counts["igdb_lookup_errors"] += 1
                continue
            if game:
                _attach_game(db, profile_id, row, game, "exact_title")
                counts["matched_by_title"] += 1
            else:
                counts["unmatched"] += 1
            db.commit()

        # Remove only items absent from a complete response. A verified IGDB game/card survives.
        for app_id, row in existing_rows.items():
            if app_id not in current:
                delete_item(db, profile_id, "steam", app_id)
                db.delete(row)
                counts["removed"] += 1
        db.commit()
        counts["unmatched"] = len(
            db.scalars(
                select(SteamLibraryItem.app_id).where(
                    SteamLibraryItem.profile_id == profile_id,
                    SteamLibraryItem.igdb_id.is_(None),
                    SteamLibraryItem.app_type.in_(["game", "dlc"]),
                )
            ).all()
        )
        counts["other_items"] = len(
            db.scalars(
                select(SteamLibraryItem.app_id).where(
                    SteamLibraryItem.profile_id == profile_id, SteamLibraryItem.app_type == "other"
                )
            ).all()
        )
        if creds.get("import_wishlist", True):
            beat()
            try:
                sync_wishlist(db, profile_id, creds, set(current), counts, skipped, beat)
            except (SteamError, IGDBError) as exc:
                db.rollback()
                logger.warning("Steam wishlist skipped: %s", exc)
                skipped.append({"source": "wishlist", "error": str(exc)})
        run = db.get(SyncRun, run_id)
        run.status = "completed"
        run.summary = {**counts, "steam_reported_count": reported_count, "skipped_sources": skipped}
        run.finished_at = utcnow()
        db.commit()
    except Exception as exc:
        logger.exception("Steam sync run %s failed", run_id)
        db.rollback()
        run = db.get(SyncRun, run_id)
        if run:
            run.status = "failed"
            run.error_message = (
                str(exc) if isinstance(exc, (IGDBError, SteamError)) else "Sync failed unexpectedly; check server logs."
            )
            run.summary = {**counts, "skipped_sources": skipped}
            run.finished_at = utcnow()
            db.commit()
