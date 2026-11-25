from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .achievements import aware, delete_item, replace_achievements
from .board import ensure_card, is_dlc, link_dlc_parent
from .config import get_settings
from .igdb import (
    IGDBError,
    add_game_by_id,
    get_games_by_ids,
    normalized_title,
    search_games,
    steam_external_game_map,
    upsert_igdb_games,
)
from .integrations import credentials_for
from .models import IGDBGame, SteamAppSchema, SteamLibraryItem, SyncRun, utcnow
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
    fetched_at = aware(cached.fetched_at) if cached else None
    if (cached is None or fetched_at is None or utcnow() - fetched_at > SCHEMA_TTL) and budget.open:
        budget.calls += 1
        try:
            definitions = fetch_schema(creds, row.app_id)
        except SteamError as exc:
            budget.failures += 1
            counts["achievement_details_failed"] += 1
            logger.warning("Steam achievement definitions for app %s skipped: %s", row.app_id, exc)
        else:
            budget.failures = 0
            if cached is None:
                cached = SteamAppSchema(app_id=row.app_id)
                db.add(cached)
            cached.achievements, cached.fetched_at = definitions, utcnow()
    if cached is None:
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
    by the next sync instead.
    """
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
    return None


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
    db.flush()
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
    ensure_card(db, profile_id, game, default_column="completed" if finished else "owned")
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
