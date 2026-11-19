from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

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
from .models import IGDBGame, SteamLibraryItem, SyncRun, utcnow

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
            row = SteamLibraryItem(
                profile_id=profile_id, app_id=app_id, source_title=name, raw_data=app, first_seen_at=now
            )
            db.add(row)
        row.source_title = name
        if row.igdb_id is None:
            row.app_type = _initial_app_type(name)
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
    # Steam-owned games land in Owned. An existing card keeps the user's placement.
    ensure_card(db, profile_id, game, default_column="owned")
    link_dlc_parent(db, game)


def run_sync(db: Session, run_id: int) -> None:
    run = db.get(SyncRun, run_id)
    if not run:
        return
    profile_id = run.profile_id
    run.status = "running"
    run.started_at = utcnow()
    db.commit()
    counts = {
        "steam_items": 0,
        "already_matched": 0,
        "matched_by_app_id": 0,
        "matched_by_title": 0,
        "igdb_lookup_errors": 0,
        "unmatched": 0,
        "removed": 0,
    }
    try:
        creds = credentials_for(db, profile_id, "steam")
        if not creds.get("api_key") or not creds.get("steam_id"):
            raise SteamError("Steam credentials are not configured")
        apps, reported_count = _fetch_owned(creds)
        # Only reconcile deletions once the complete response has been validated.
        current = _store_source_rows(db, profile_id, apps)
        counts["steam_items"] = len(current)
        db.commit()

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
        run.summary = {**counts, "steam_reported_count": reported_count}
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
            run.summary = counts
            run.finished_at = utcnow()
            db.commit()
