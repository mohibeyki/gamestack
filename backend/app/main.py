from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Collection
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, defer, joinedload

from . import achievements as achievement_data
from . import activity as activity_data
from . import gog, psn
from . import review as review_data
from . import upcoming as upcoming_data
from .board import ensure_card, is_dlc, link_dlc_parent
from .config import get_settings
from .database import SessionLocal, get_db, is_sqlite
from .export import build_export, export_csv, filename_for
from .igdb import IGDBError, add_game_by_id, backfill_time_to_beat, search_games
from .igdb import test_connection as test_igdb_connection
from .integrations import (
    credentials_for,
    delete_credentials,
    integration_status,
    lock_credentials,
    merge_credentials,
    save_credentials,
)
from .models import (
    BoardCard,
    BoardColumn,
    DismissedGame,
    GameRelationship,
    GOGLibraryItem,
    IGDBGame,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
    SyncRun,
    iso_utc,
    utcnow,
)
from .profiles import PROFILE_HEADER, current_profile
from .profiles import router as profiles_router
from .schemas import (
    AddIGDBGame,
    CardMove,
    CardsDelete,
    CardsMove,
    CardUpdate,
    ColumnCreate,
    ColumnReorder,
    ColumnUpdate,
    GOGCredentials,
    IGDBCredentials,
    ManualMatch,
    PSNCredentials,
    SteamCredentials,
    SteamItemClassification,
    SteamSettings,
)
from .security import CredentialError, validate_key
from .steam import SteamError, run_sync
from .steam import test_connection as test_steam_connection

logger = logging.getLogger("gamestack")
# httpx logs every request URL at INFO, and Steam puts the API key in the query string.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# A sync that has not finished after this long is assumed to have died with its process.
STALE_SYNC = timedelta(minutes=30)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        validate_key()
    except CredentialError as exc:
        logger.warning("%s. Profiles will not be able to save or use stored credentials.", exc)
    if is_sqlite:
        # SQLite means one process: any run still marked active belongs to a previous, dead process.
        with SessionLocal() as db:
            db.execute(
                update(SyncRun)
                .where(SyncRun.status.in_(["queued", "running"]))
                .values(status="failed", error_message="Interrupted by a server restart", finished_at=utcnow())
            )
            db.commit()
    yield


settings = get_settings()
app = FastAPI(
    title="Gamestack",
    version="0.2.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
)
app.include_router(profiles_router)
origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type", PROFILE_HEADER],
)

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; "
        "img-src 'self' https://images.igdb.com https://image.api.playstation.com https://*.playstation.net "
        "https://*.gog.com https://images.gog-statics.com https://*.steamstatic.com https://*.akamaihd.net data:; "
        "style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for key, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response


@app.exception_handler(CredentialError)
async def credential_error(_: Request, exc: CredentialError):
    return JSONResponse({"detail": str(exc)}, status_code=503)


# ---------------------------------------------------------------------------------------------------
# helpers


def _owned_or_404(db: Session, model: type, key: int, profile: Profile, label: str):
    """Fetch a row by id only if it belongs to the profile; another profile's row looks like it doesn't exist."""
    row = db.get(model, key)
    if row is None or row.profile_id != profile.id:
        raise HTTPException(404, f"{label} not found")
    return row


def _hours(seconds: int | None) -> float | None:
    return round(seconds / 3600, 1) if seconds else None


def _time_to_beat(game: IGDBGame) -> dict[str, Any] | None:
    """IGDB time to beat in hours (one decimal); null when IGDB has no figure at all."""
    values = {"hastily": game.ttb_hastily, "normally": game.ttb_normally, "completely": game.ttb_completely}
    if not any(values.values()):
        return None
    return {**{key: _hours(value) for key, value in values.items()}, "count": game.ttb_count}


def beat_seconds(game: IGDBGame) -> int | None:
    """The one estimate used for the backlog total: the main story, else the rushed or the full time."""
    return game.ttb_normally or game.ttb_hastily or game.ttb_completely or None


def _game_summary(game: IGDBGame) -> dict[str, Any]:
    return {
        "igdb_id": game.igdb_id,
        "name": game.name,
        "slug": game.slug,
        "cover_url": game.cover_url,
        "aggregated_rating": game.aggregated_rating,
        "release_date": game.release_date.isoformat() if game.release_date else None,
        "time_to_beat": _time_to_beat(game),
    }


def _store_out(item: SteamLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    out = {
        "platform": "Steam",
        "app_id": item.app_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": iso_utc(item.last_played_at),
        # Same fields as PlayStation trophies, so a cover shows one progress figure whatever the store.
        "trophy_progress": None,
        "platinum": False,
        "achievements_earned": item.achievements_earned,
        "achievements_total": item.achievements_total,
        "perfect": False,
        "last_trophy_at": iso_utc(item.last_achievement_at),
    }
    if item.achievements_total:
        earned = item.achievements_earned or 0
        out["trophy_progress"] = min(earned * 100 // item.achievements_total, 100)
        out["perfect"] = earned >= item.achievements_total
    if detailed:
        out["playtime_2weeks"] = item.playtime_2weeks
    return out


def _psn_sources(item: PSNLibraryItem) -> list[str]:
    return [part for part in (item.sources or "").split(",") if part] or ["played"]


def _psn_owned(item: PSNLibraryItem) -> bool:
    """Bought, per the purchased list or the played list's "how it was obtained" field."""
    return "purchased" in _psn_sources(item) or bool((item.raw_data or {}).get("owned"))


def _psn_store_out(item: PSNLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    return {
        "platform": "PlayStation",
        "app_id": item.title_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": iso_utc(item.last_played_at),
        "platforms": _platform_list(item.platforms),
        "image_url": item.image_url,
        "trophy_progress": item.trophy_progress,
        "platinum": bool(item.platinum),
        "perfect": psn.is_perfect(item.platinum, item.trophy_progress),
        "ps_plus": bool(item.ps_plus),
        "owned": _psn_owned(item),
        "last_trophy_at": iso_utc(item.last_trophy_at),
    }


def _psn_item_out(row: PSNLibraryItem) -> dict[str, Any]:
    return {
        "title_id": row.title_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "platforms": _platform_list(row.platforms),
        "playtime_forever": row.playtime_forever,
        "last_played_at": iso_utc(row.last_played_at),
        "sources": _psn_sources(row),
        "owned": _psn_owned(row),
        "ps_plus": bool(row.ps_plus),
        "image_url": row.image_url,
        "trophy_progress": row.trophy_progress,
        "platinum": bool(row.platinum),
    }


def _gog_store_out(item: GOGLibraryItem) -> dict[str, Any]:
    # No playtime or progress: the same keys as the other stores so covers and stats treat it alike.
    return {
        "platform": "GOG",
        "app_id": item.product_id,
        "title": item.source_title,
        "playtime_forever": None,
        "last_played_at": None,
        "image_url": item.image_url,
        "trophy_progress": None,
        "platinum": False,
        "perfect": False,
    }


def _gog_item_out(row: GOGLibraryItem) -> dict[str, Any]:
    return {
        "product_id": row.product_id,
        "title": row.source_title,
        "app_type": row.app_type,
        "igdb_id": row.igdb_id,
        "image_url": row.image_url,
    }


def _stores_by_game(
    db: Session, profile_id: int, igdb_ids: Collection[int] | None = None
) -> dict[int, list[dict[str, Any]]]:
    """Every matched Steam, PlayStation and GOG item of the profile, grouped by IGDB id (one query per table).
    `igdb_ids` limits it to those games; raw_data is only loaded where it is used (PlayStation ownership)."""
    stores: dict[int, list[dict[str, Any]]] = {}
    if igdb_ids is not None and not igdb_ids:
        return stores
    for model, out, keep_raw in (
        (SteamLibraryItem, _store_out, False),
        (PSNLibraryItem, _psn_store_out, True),
        (GOGLibraryItem, _gog_store_out, False),
    ):
        query = select(model).where(model.profile_id == profile_id, model.igdb_id.is_not(None))
        if igdb_ids is not None:
            query = query.where(model.igdb_id.in_(igdb_ids))
        if not keep_raw:
            query = query.options(defer(model.raw_data))
        for item in db.scalars(query):
            stores.setdefault(item.igdb_id, []).append(out(item))
    return stores


def _platform_list(value: str | None) -> list[str]:
    return [part for part in (value or "").split(",") if part]


def _card_fields(card: BoardCard) -> dict[str, Any]:
    return {
        "notes": card.notes,
        "user_rating": card.user_rating,
        "finish_date": card.finish_date.isoformat() if card.finish_date else None,
    }


def _cards_out(db: Session, profile_id: int, cards: list[BoardCard]) -> list[dict[str, Any] | None]:
    """Board-card JSON for each card (None for a card whose game is missing), in the order given."""
    card_game_ids = {card.igdb_id for card in cards}
    stores_by_game = _stores_by_game(db, profile_id, card_game_ids)
    dlc_by_parent: dict[int, list[int]] = {}
    if card_game_ids:
        for rel in db.scalars(
            select(GameRelationship).where(
                GameRelationship.kind == "dlc", GameRelationship.parent_igdb_id.in_(card_game_ids)
            )
        ):
            dlc_by_parent.setdefault(rel.parent_igdb_id, []).append(rel.child_igdb_id)
    dlc_ids = {child for children in dlc_by_parent.values() for child in children}
    dlc_games = (
        {
            g.igdb_id: g
            for g in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_(dlc_ids)).options(defer(IGDBGame.raw_data)))
        }
        if dlc_ids
        else {}
    )
    out: list[dict[str, Any] | None] = []
    for card in cards:
        game = card.game
        if not game:
            out.append(None)
            continue
        out.append(
            {
                "id": card.id,
                "igdb_id": game.igdb_id,
                "position": card.position,
                **_card_fields(card),
                "game": _game_summary(game),
                "stores": stores_by_game.get(game.igdb_id, []),
                "dlc": [_game_summary(dlc_games[i]) for i in dlc_by_parent.get(game.igdb_id, []) if i in dlc_games],
            }
        )
    return out


def _reindex(db: Session, profile_id: int, column_id: int) -> None:
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile_id, BoardCard.column_id == column_id)
        .order_by(BoardCard.position, BoardCard.id)
    ).all()
    for i, card in enumerate(cards, 1):
        card.position = i * 1024


def _run_sync_task(run_id: int) -> None:
    with SessionLocal() as db:
        run = db.get(SyncRun, run_id)
        runner = {"psn": psn.run_sync, "gog": gog.run_sync}.get(run.platform if run else "", run_sync)
        runner(db, run_id)


def _run_out(run: SyncRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "platform": run.platform,
        "status": run.status,
        "started_at": iso_utc(run.started_at),
        "finished_at": iso_utc(run.finished_at),
        "summary": run.summary or {},
        "error_message": run.error_message,
    }


# ---------------------------------------------------------------------------------------------------
# automatic sync: any request for a profile refreshes stores whose last sync is older than AUTO_SYNC_HOURS

AUTO_SYNC_CHECK_EVERY = 300  # seconds; how often one process looks at the database for a given profile
_auto_sync_checked: dict[int, float] = {}
_auto_sync_lock = threading.Lock()
AUTO_SYNC_PLATFORMS = (("steam", "Steam"), ("psn", "PlayStation"), ("gog", "GOG"))


def _syncing_platforms(db: Session, profile_id: int) -> list[str]:
    """Platforms with a queued or running sync that is not stale, in the order they are listed in the UI."""
    now = utcnow()
    active = db.execute(
        select(SyncRun.platform, SyncRun.started_at, SyncRun.heartbeat_at).where(
            SyncRun.profile_id == profile_id, SyncRun.status.in_(["queued", "running"])
        )
    ).all()
    platforms = {p for p, started, beat in active if now - _aware(beat or started) <= STALE_SYNC}
    return [platform for platform, _ in AUTO_SYNC_PLATFORMS if platform in platforms]


def _due_for_check(profile_id: int) -> bool:
    now = time.monotonic()
    with _auto_sync_lock:
        last = _auto_sync_checked.get(profile_id)
        if last is not None and now - last < AUTO_SYNC_CHECK_EVERY:
            return False
        _auto_sync_checked[profile_id] = now
        return True


def maybe_auto_sync(background_tasks: BackgroundTasks, profile: Profile, db: Session) -> list[str]:
    """Queue a sync for each connected store whose last sync started more than AUTO_SYNC_HOURS ago.

    Failed runs count too, so a broken connection is retried once a day rather than on every request.
    Returns the platforms that were queued. Never raises: this must not break the request it rides on.
    """
    hours = get_settings().auto_sync_hours
    if hours <= 0 or not _due_for_check(profile.id):
        return []
    queued: list[str] = []
    try:
        status = integration_status(db, profile.id)
        if not status["igdb"]["configured"]:
            return []  # without IGDB every sync would fail at the matching step
        cutoff = utcnow() - timedelta(hours=hours)
        for platform, label in AUTO_SYNC_PLATFORMS:
            if not status[platform]["configured"]:
                continue
            last = db.scalar(
                select(func.max(SyncRun.started_at)).where(
                    SyncRun.profile_id == profile.id, SyncRun.platform == platform
                )
            )
            if last is not None and _aware(last) > cutoff:
                continue
            try:
                _start_sync(background_tasks, profile, db, platform, label, True, "")
                queued.append(platform)
            except HTTPException:
                pass  # one is already running
    except Exception:
        db.rollback()
        logger.exception("Automatic sync check failed for profile %s", profile.id)
    return queued


TTB_BACKFILL_EVERY = 900  # seconds between backfill attempts per profile and process
TTB_BACKFILL_BATCH = 100  # games per attempt: one IGDB request
_ttb_next: dict[int, float] = {}


def _run_ttb_backfill(profile_id: int) -> None:
    with SessionLocal() as db:
        try:
            backfill_time_to_beat(db, profile_id, TTB_BACKFILL_BATCH)
        except IGDBError:
            _ttb_next[profile_id] = time.monotonic() + 4 * TTB_BACKFILL_EVERY  # IGDB is unhappy: back off for an hour
        except Exception:
            db.rollback()
            logger.exception("Time-to-beat backfill failed for profile %s", profile_id)


def maybe_backfill_time_to_beat(background_tasks: BackgroundTasks, profile: Profile, db: Session) -> bool:
    """Queue a bounded IGDB lookup of missing time to beat after a board load. The response itself reads only the
    local database; this runs afterwards, at most every TTB_BACKFILL_EVERY seconds per profile. Never raises."""
    now = time.monotonic()
    with _auto_sync_lock:
        if _ttb_next.get(profile.id, 0) > now:
            return False
        _ttb_next[profile.id] = now + TTB_BACKFILL_EVERY
    try:
        if not integration_status(db, profile.id)["igdb"]["configured"]:
            return False
        background_tasks.add_task(_run_ttb_backfill, profile.id)
        return True
    except Exception:
        db.rollback()
        logger.exception("Time-to-beat backfill check failed for profile %s", profile.id)
        return False


def active_profile(
    background_tasks: BackgroundTasks, profile: Profile = Depends(current_profile), db: Session = Depends(get_db)
) -> Profile:
    """The chosen profile, plus a cheap check that kicks off any overdue store syncs in the background."""
    maybe_auto_sync(background_tasks, profile, db)
    return profile


# ---------------------------------------------------------------------------------------------------
# health (open, so orchestrator probes work)


@app.get("/api/v1/health")
def health():
    return {"ok": True}


@app.get("/api/v1/ready")
def ready(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(503, "Database unavailable") from exc
    return {"ok": True}


# ---------------------------------------------------------------------------------------------------
# board


@app.get("/api/v1/board")
def get_board(
    background_tasks: BackgroundTasks, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position, BoardColumn.id)
    ).all()
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile.id)
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        .order_by(BoardCard.column_id, BoardCard.position, BoardCard.id)
    ).all()
    maybe_backfill_time_to_beat(background_tasks, profile, db)
    cards_by_column: dict[int, list[dict[str, Any]]] = {column.id: [] for column in columns}
    for card, out in zip(cards, _cards_out(db, profile.id, cards)):
        if out:
            cards_by_column.setdefault(card.column_id, []).append(out)
    return {
        "columns": [
            {"id": c.id, "name": c.name, "position": c.position, "cards": cards_by_column.get(c.id, [])}
            for c in columns
        ],
        # Stores syncing right now (including ones this very request queued), so the UI can say so
        # without racing a separate sync-runs request.
        "syncing": _syncing_platforms(db, profile.id),
    }


@app.post("/api/v1/columns", status_code=201)
def create_column(payload: ColumnCreate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Column name cannot be empty")
    last = db.scalar(select(func.max(BoardColumn.position)).where(BoardColumn.profile_id == profile.id)) or 0
    column = BoardColumn(profile_id=profile.id, name=name, position=last + 1024)
    db.add(column)
    db.commit()
    return {"id": column.id, "name": column.name, "position": column.position}


@app.patch("/api/v1/columns/{column_id}")
def update_column(
    column_id: int, payload: ColumnUpdate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    column = _owned_or_404(db, BoardColumn, column_id, profile, "Column")
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Column name cannot be empty")
    column.name = name
    db.commit()
    return {"id": column.id, "name": column.name, "position": column.position}


@app.delete("/api/v1/columns/{column_id}", status_code=204)
def delete_column(column_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    column = _owned_or_404(db, BoardColumn, column_id, profile, "Column")
    if (db.scalar(select(func.count(BoardColumn.id)).where(BoardColumn.profile_id == profile.id)) or 0) < 2:
        raise HTTPException(409, "The board must keep at least one column")
    if db.scalar(select(BoardCard.id).where(BoardCard.column_id == column_id).limit(1)):
        raise HTTPException(409, "Move or remove the column's cards before deleting it")
    db.delete(column)
    db.commit()


@app.put("/api/v1/columns/order")
def reorder_columns(payload: ColumnReorder, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position)
    ).all()
    by_id = {column.id: column for column in columns}
    if len(payload.column_ids) != len(columns) or set(payload.column_ids) != set(by_id):
        raise HTTPException(400, "column_ids must contain every board column exactly once")
    # Temporary unique positions avoid unique-constraint collisions while swapping.
    for index, column_id in enumerate(payload.column_ids, 1):
        by_id[column_id].position = -index
    db.flush()
    for index, column_id in enumerate(payload.column_ids, 1):
        by_id[column_id].position = index * 1024
    db.commit()
    return {"ok": True}


@app.patch("/api/v1/cards/{card_id}/move")
def move_card(
    card_id: int, payload: CardMove, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    card = _owned_or_404(db, BoardCard, card_id, profile, "Card")
    target = _owned_or_404(db, BoardColumn, payload.target_column_id, profile, "Target column")
    origin_id = card.column_id
    target_cards = [
        item
        for item in db.scalars(
            select(BoardCard)
            .where(BoardCard.profile_id == profile.id, BoardCard.column_id == target.id)
            .order_by(BoardCard.position, BoardCard.id)
        )
        if item.id != card.id
    ]
    if payload.before_card_id is not None:
        before_index = next((i for i, item in enumerate(target_cards) if item.id == payload.before_card_id), None)
        if before_index is None:
            raise HTTPException(400, "before_card_id must belong to the target column")
        target_cards.insert(before_index, card)
    else:
        target_cards.append(card)
    card.column_id = target.id
    for index, item in enumerate(target_cards, 1):
        item.position = index * 1024
    db.flush()
    if origin_id != target.id:
        _reindex(db, profile.id, origin_id)
    db.commit()
    full = _cards_out(db, profile.id, [card])[0]
    return {"ok": True, "card_id": card.id, "column_id": card.column_id, "position": card.position, "card": full}


@app.post("/api/v1/cards/move")
def move_cards(payload: CardsMove, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Move several cards to the end of one status, in the order given. All of them move or none does."""
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    target = _owned_or_404(db, BoardColumn, payload.target_column_id, profile, "Target column")
    found = {
        card.id: card
        for card in db.scalars(
            select(BoardCard)
            .where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))
            .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        )
    }
    if len(found) != len(ids):  # another profile's card looks like a missing one
        raise HTTPException(404, "Card not found")
    cards = [found[card_id] for card_id in ids]
    # before_card_id: the card that followed it in its old status (any card, moved or not), for an exact Undo.
    following: dict[int, int | None] = {}
    for column_id in {card.column_id for card in cards}:
        old_order = db.scalars(
            select(BoardCard.id)
            .where(BoardCard.profile_id == profile.id, BoardCard.column_id == column_id)
            .order_by(BoardCard.position, BoardCard.id)
        ).all()
        following.update(zip(old_order, [*old_order[1:], None]))
    previous = [
        {
            "card_id": card.id,
            "column_id": card.column_id,
            "position": card.position,
            "before_card_id": following.get(card.id),
        }
        for card in cards
    ]
    origins = {card.column_id for card in cards} - {target.id}
    moving = set(ids)
    rest = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile.id, BoardCard.column_id == target.id, BoardCard.id.not_in(moving))
        .order_by(BoardCard.position, BoardCard.id)
    ).all()
    for card in cards:
        card.column_id = target.id
    for index, card in enumerate([*rest, *cards], 1):
        card.position = index * 1024
    db.flush()
    for origin_id in origins:
        _reindex(db, profile.id, origin_id)
    db.commit()
    return {
        "ok": True,
        "column_id": target.id,
        "previous": previous,
        "cards": _cards_out(db, profile.id, cards),
    }


def _remove_cards(db: Session, profile_id: int, cards: list[BoardCard]) -> None:
    """Delete cards, remember the games as dismissed (with their personal fields) and reindex the columns.
    Store items, playtime and achievements stay; the games simply leave the library."""
    columns = {card.column_id for card in cards}
    for card in cards:
        dismissed = db.get(DismissedGame, (profile_id, card.igdb_id))
        if dismissed is None:
            dismissed = DismissedGame(profile_id=profile_id, igdb_id=card.igdb_id)
            db.add(dismissed)
        dismissed.notes, dismissed.user_rating, dismissed.finish_date = card.notes, card.user_rating, card.finish_date
        dismissed.dismissed_at = datetime.now(timezone.utc)
        dismissed.added_at = card.created_at
        db.delete(card)
    db.flush()
    for column_id in columns:
        _reindex(db, profile_id, column_id)
    db.commit()


@app.post("/api/v1/cards/delete", status_code=204)
def delete_cards(payload: CardsDelete, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Remove several cards from the library. All of them go or none does."""
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    cards = db.scalars(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))).all()
    if len(cards) != len(ids):  # another profile's card looks like a missing one
        raise HTTPException(404, "Card not found")
    _remove_cards(db, profile.id, list(cards))
    return Response(status_code=204)


@app.delete("/api/v1/cards/{card_id}", status_code=204)
def delete_card(card_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Remove a card from the library (the game is not re-added by store syncs until added again)."""
    card = _owned_or_404(db, BoardCard, card_id, profile, "Card")
    _remove_cards(db, profile.id, [card])
    return Response(status_code=204)


@app.patch("/api/v1/cards/{card_id}")
def update_card(
    card_id: int, payload: CardUpdate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    card = _owned_or_404(db, BoardCard, card_id, profile, "Card")
    for field in payload.model_fields_set:
        value = getattr(payload, field)
        if field == "notes" and value is None:
            value = ""  # the column is NOT NULL; clearing notes means an empty string
        setattr(card, field, value)
    db.commit()
    return {"id": card.id, **_card_fields(card)}


# ---------------------------------------------------------------------------------------------------
# IGDB catalog


@app.get("/api/v1/igdb/search")
def igdb_search(
    q: str = Query(min_length=1, max_length=200),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    try:
        records = search_games(db, profile.id, q.strip())
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc
    output = []
    for record in records:
        if not record.get("id") or not record.get("name"):
            continue
        cover = record.get("cover") or {}
        cover_url = cover.get("url") if isinstance(cover, dict) else None
        if cover_url and cover_url.startswith("//"):
            cover_url = "https:" + cover_url
        output.append(
            {
                "igdb_id": int(record["id"]),
                "name": record["name"],
                "slug": record.get("slug"),
                "cover_url": cover_url,
                "aggregated_rating": record.get("aggregated_rating"),
            }
        )
    return {"results": output}


@app.post("/api/v1/games", status_code=201)
def add_game(payload: AddIGDBGame, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    try:
        game = add_game_by_id(db, profile.id, payload.igdb_id)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc
    card = ensure_card(db, profile.id, game, payload.column_id, explicit=True)
    db.commit()
    return {"game": _game_summary(game), "card_id": card.id if card else None, "is_dlc": is_dlc(game)}


@app.get("/api/v1/games/{igdb_id}")
def get_game_detail(igdb_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    game = db.get(IGDBGame, igdb_id)
    if not game:
        raise HTTPException(404, "IGDB game not found; add it through IGDB search or ID first")
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.igdb_id == igdb_id))
    steam_sources = db.scalars(
        select(SteamLibraryItem).where(SteamLibraryItem.profile_id == profile.id, SteamLibraryItem.igdb_id == igdb_id)
    ).all()
    psn_sources = db.scalars(
        select(PSNLibraryItem).where(PSNLibraryItem.profile_id == profile.id, PSNLibraryItem.igdb_id == igdb_id)
    ).all()
    gog_sources = db.scalars(
        select(GOGLibraryItem).where(GOGLibraryItem.profile_id == profile.id, GOGLibraryItem.igdb_id == igdb_id)
    ).all()
    dlc_games = db.scalars(
        select(IGDBGame)
        .join(GameRelationship, GameRelationship.child_igdb_id == IGDBGame.igdb_id)
        .where(GameRelationship.parent_igdb_id == igdb_id, GameRelationship.kind == "dlc")
        .options(defer(IGDBGame.raw_data))
    ).all()
    return {
        "game": _game_summary(game),
        "igdb_data": game.raw_data,
        "card": {"id": card.id, **_card_fields(card), "column_id": card.column_id} if card else None,
        "stores": [_store_out(item, detailed=True) for item in steam_sources]
        + [_psn_store_out(item, detailed=True) for item in psn_sources]
        + [_gog_store_out(item) for item in gog_sources],
        "dlc": [_game_summary(item) for item in dlc_games],
    }


@app.get("/api/v1/games/{igdb_id}/achievements")
def get_game_achievements(
    igdb_id: int,
    reveal: bool = Query(False),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    """Achievements and trophies of one game, per store list. `reveal=1` unmasks hidden locked ones."""
    if not db.get(IGDBGame, igdb_id):
        raise HTTPException(404, "IGDB game not found")
    return achievement_data.game_achievements(db, profile.id, igdb_id, reveal=reveal)


@app.get("/api/v1/games/{igdb_id}/activity")
def get_game_activity(igdb_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Cumulative playtime of one game over time, from the playtime snapshots (empty before the second sync)."""
    if not db.get(IGDBGame, igdb_id):
        raise HTTPException(404, "IGDB game not found")
    return {"igdb_id": igdb_id, "playtime_history": activity_data.game_history(db, profile.id, igdb_id)}


@app.get("/api/v1/activity")
def get_activity(
    days: int = Query(activity_data.DEFAULT_DAYS, ge=1, le=activity_data.MAX_DAYS),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    """Playtime gained per UTC day and per game over the last `days` days (today included), from the snapshots."""
    return activity_data.activity(db, profile.id, days)


@app.get("/api/v1/review/{year}")
def get_review(
    year: int = PathParam(ge=review_data.MIN_YEAR, le=review_data.MAX_YEAR),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    return review_data.review(db, profile.id, year)


@app.get("/api/v1/upcoming")
def get_upcoming(
    today: date | None = Query(None, description="The client's local date, YYYY-MM-DD"),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    return upcoming_data.upcoming(db, profile.id, today)


@app.get("/api/v1/achievements/recent")
def recent_achievements(
    limit: int = Query(50, ge=1, le=achievement_data.MAX_RECENT),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    """The profile's latest unlocks across its library, newest first."""
    return {"unlocks": achievement_data.recent_unlocks(db, profile.id, limit)}


# ---------------------------------------------------------------------------------------------------
# integrations (credentials are per profile; instance-wide ones from the environment are the fallback)


@app.get("/api/v1/integrations")
def get_integrations(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    # Presence and masked ids only; a secret is never returned.
    return integration_status(db, profile.id)


@app.put("/api/v1/integrations/igdb")
def set_igdb_credentials(
    payload: IGDBCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    existing = credentials_for(db, profile.id, "igdb")
    client_id = (payload.client_id or "").strip() or existing.get("client_id", "")
    client_secret = payload.client_secret or existing.get("client_secret", "")
    if not client_id or not client_secret:
        raise HTTPException(400, "Enter both Twitch Client ID and Client Secret")
    save_credentials(db, profile.id, "igdb", {"client_id": client_id, "client_secret": client_secret})
    return {"configured": True}


@app.post("/api/v1/integrations/igdb/test")
def test_igdb(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    try:
        count = test_igdb_connection(db, profile.id)
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"connected": True, "sample_result_count": count}


@app.put("/api/v1/integrations/steam")
def set_steam_credentials(
    payload: SteamCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    lock_credentials(db, profile.id, "steam")  # held until save_credentials commits: no lost import_wishlist change
    existing = credentials_for(db, profile.id, "steam")
    api_key = payload.api_key or existing.get("api_key", "")
    steam_id = (payload.steam_id or "").strip() or existing.get("steam_id", "")
    if not api_key or not steam_id:
        raise HTTPException(400, "Enter a SteamID64 (and a Steam API key, unless this server provides one)")
    if not steam_id.isdigit() or len(steam_id) != 17:
        raise HTTPException(400, "SteamID64 must be a 17-digit number")
    # Store only what the profile typed, so a server-provided key is not copied into their row.
    stored: dict[str, Any] = {"steam_id": steam_id}
    if not existing["import_wishlist"]:
        stored["import_wishlist"] = False
    if payload.api_key:
        stored["api_key"] = payload.api_key
    elif existing.get("api_key") and existing["api_key"] != get_settings().steam_api_key:
        stored["api_key"] = existing["api_key"]
    save_credentials(db, profile.id, "steam", stored)
    return {"configured": True, "steam_id_hint": "••••" + steam_id[-4:]}


@app.put("/api/v1/integrations/steam/settings")
def set_steam_settings(
    payload: SteamSettings, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    """Per-profile Steam options. Only the fields sent change; credentials are left as they are."""
    if payload.import_wishlist is not None:
        merge_credentials(db, profile.id, "steam", {"import_wishlist": payload.import_wishlist})
    return {"import_wishlist": credentials_for(db, profile.id, "steam")["import_wishlist"]}


@app.post("/api/v1/integrations/steam/test")
def test_steam(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    try:
        return test_steam_connection(db, profile.id)
    except SteamError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.put("/api/v1/integrations/psn")
def set_psn_credentials(
    payload: PSNCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    try:
        npsso = psn.parse_npsso(payload.npsso)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return psn.connect(db, profile.id, npsso)
    except psn.PSNError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/v1/integrations/psn/test")
def test_psn(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    if not integration_status(db, profile.id)["psn"]["configured"]:
        raise HTTPException(409, "Connect PlayStation first")
    try:
        return psn.test_connection(db, profile.id)
    except psn.PSNError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/v1/integrations/psn", status_code=204)
def disconnect_psn(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    delete_credentials(db, profile.id, "psn")


@app.put("/api/v1/integrations/gog")
def set_gog_credentials(
    payload: GOGCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    try:
        code = gog.parse_code(payload.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return gog.connect(db, profile.id, code)
    except gog.GOGError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/v1/integrations/gog/test")
def test_gog(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    if not integration_status(db, profile.id)["gog"]["configured"]:
        raise HTTPException(409, "Connect GOG first")
    try:
        return gog.test_connection(db, profile.id)
    except gog.GOGError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/v1/integrations/gog", status_code=204)
def disconnect_gog(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    delete_credentials(db, profile.id, "gog")


# ---------------------------------------------------------------------------------------------------
# sync


def _start_sync(
    background_tasks: BackgroundTasks,
    profile: Profile,
    db: Session,
    platform: str,
    label: str,
    configured: bool,
    not_configured_message: str,
) -> dict[str, Any]:
    """Queue a sync for one platform, refusing a second one while another is active (stale runs are failed)."""
    active_states = ["queued", "running"]
    active = db.scalars(
        select(SyncRun).where(
            SyncRun.profile_id == profile.id, SyncRun.platform == platform, SyncRun.status.in_(active_states)
        )
    ).all()
    now = utcnow()
    for old in active:
        # Stale means no sign of life: a running sync beats while it works, a queued one never started.
        if now - _aware(old.heartbeat_at or old.started_at) > STALE_SYNC:
            old.status, old.finished_at = "failed", now
            old.error_message = "Timed out; the sync process most likely stopped"
    db.commit()
    busy = f"A {label} sync is already in progress"
    if any(run.status in active_states for run in active):
        raise HTTPException(409, busy)
    if not configured:
        raise HTTPException(409, not_configured_message)
    run = SyncRun(profile_id=profile.id, platform=platform, status="queued", summary={})
    db.add(run)
    db.commit()
    # Two simultaneous requests can both pass the check above; the one with the higher id backs off.
    earlier = db.scalar(
        select(SyncRun.id).where(
            SyncRun.profile_id == profile.id,
            SyncRun.platform == platform,
            SyncRun.status.in_(active_states),
            SyncRun.id < run.id,
        )
    )
    if earlier:
        db.delete(run)
        db.commit()
        raise HTTPException(409, busy)
    background_tasks.add_task(_run_sync_task, run.id)
    return {"id": run.id, "status": run.status}


@app.post("/api/v1/sync/steam", status_code=202)
def start_steam_sync(
    background_tasks: BackgroundTasks, profile: Profile = Depends(current_profile), db: Session = Depends(get_db)
):
    return _start_sync(
        background_tasks,
        profile,
        db,
        "steam",
        "Steam",
        integration_status(db, profile.id)["steam"]["configured"],
        "Configure Steam in the Sync tab before syncing",
    )


@app.post("/api/v1/sync/psn", status_code=202)
def start_psn_sync(
    background_tasks: BackgroundTasks, profile: Profile = Depends(current_profile), db: Session = Depends(get_db)
):
    return _start_sync(
        background_tasks,
        profile,
        db,
        "psn",
        "PlayStation",
        integration_status(db, profile.id)["psn"]["configured"],
        "Connect PlayStation in the Sync tab before syncing",
    )


@app.post("/api/v1/sync/gog", status_code=202)
def start_gog_sync(
    background_tasks: BackgroundTasks, profile: Profile = Depends(current_profile), db: Session = Depends(get_db)
):
    return _start_sync(
        background_tasks,
        profile,
        db,
        "gog",
        "GOG",
        integration_status(db, profile.id)["gog"]["configured"],
        "Connect GOG in the Sync tab before syncing",
    )


@app.get("/api/v1/sync/runs")
def list_sync_runs(
    limit: int = Query(default=20, ge=1, le=100),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    runs = db.scalars(
        select(SyncRun).where(SyncRun.profile_id == profile.id).order_by(SyncRun.id.desc()).limit(limit)
    ).all()
    return {"runs": [_run_out(run) for run in runs]}


@app.get("/api/v1/sync/runs/{run_id}")
def get_sync_run(run_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return _run_out(_owned_or_404(db, SyncRun, run_id, profile, "Sync run"))


@app.get("/api/v1/sync/steam/items")
def steam_items(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(SteamLibraryItem)
        .where(SteamLibraryItem.profile_id == profile.id)
        .order_by(SteamLibraryItem.source_title)
    ).all()
    return {
        "items": [
            {
                "app_id": row.app_id,
                "title": row.source_title,
                "app_type": row.app_type,
                "igdb_id": row.igdb_id,
                "playtime_forever": row.playtime_forever,
                "last_played_at": iso_utc(row.last_played_at),
                "achievements_earned": row.achievements_earned,
                "achievements_total": row.achievements_total,
            }
            for row in rows
        ]
    }


@app.get("/api/v1/sync/steam/unmatched")
def unmatched_steam(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(SteamLibraryItem)
        .where(
            SteamLibraryItem.profile_id == profile.id,
            SteamLibraryItem.igdb_id.is_(None),
            SteamLibraryItem.app_type.in_(["game", "dlc"]),
        )
        .order_by(SteamLibraryItem.source_title)
    ).all()
    return {
        "items": [
            {
                "app_id": row.app_id,
                "title": row.source_title,
                "app_type": row.app_type,
                "playtime_forever": row.playtime_forever,
            }
            for row in rows
        ]
    }


@app.patch("/api/v1/sync/steam/items/{app_id}/classification")
def classify_steam_item(
    app_id: str,
    payload: SteamItemClassification,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    row = db.get(SteamLibraryItem, (profile.id, app_id))
    if not row:
        raise HTTPException(404, "Steam library item not found")
    row.app_type = payload.app_type
    db.commit()
    return {"app_id": row.app_id, "app_type": row.app_type}


def _manual_match(db: Session, profile: Profile, row: SteamLibraryItem | PSNLibraryItem | GOGLibraryItem, igdb_id: int):
    try:
        game = add_game_by_id(db, profile.id, igdb_id)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc
    row.igdb_id = game.igdb_id
    row.match_method = "manual"
    row.app_type = "dlc" if is_dlc(game) else "game"
    # Owned games default to Owned; an existing card keeps its placement. DLC nests under its base game.
    ensure_card(db, profile.id, game, default_column="owned", explicit=True)
    link_dlc_parent(db, game)
    db.commit()
    return {"matched": True, "game": _game_summary(game)}


@app.post("/api/v1/sync/steam/items/{app_id}/match")
def match_steam_item(
    app_id: str, payload: ManualMatch, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    row = db.get(SteamLibraryItem, (profile.id, app_id))
    if not row:
        raise HTTPException(404, "Steam library item not found")
    return _manual_match(db, profile, row, payload.igdb_id)


@app.get("/api/v1/sync/psn/items")
def psn_items(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(PSNLibraryItem).where(PSNLibraryItem.profile_id == profile.id).order_by(PSNLibraryItem.source_title)
    ).all()
    return {"items": [_psn_item_out(row) for row in rows]}


@app.get("/api/v1/sync/psn/unmatched")
def unmatched_psn(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(PSNLibraryItem)
        .where(
            PSNLibraryItem.profile_id == profile.id,
            psn.listed_unmatched(),
        )
        .order_by(PSNLibraryItem.source_title)
    ).all()
    keys = ("title_id", "title", "app_type", "platforms", "playtime_forever", "sources", "ps_plus", "image_url")
    extra = ("trophy_progress", "platinum")
    return {"items": [{k: v for k, v in _psn_item_out(row).items() if k in keys + extra} for row in rows]}


# title_id looks like "concept:123", so these take the rest of the path (the client may also percent-encode it).
@app.get("/api/v1/sync/psn/items/{title_id:path}/candidates")
def psn_candidates(title_id: str, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    row = db.get(PSNLibraryItem, (profile.id, title_id))
    if not row:
        raise HTTPException(404, "PlayStation library item not found")
    try:
        return {"candidates": psn.suggestions(db, profile.id, row)}
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.patch("/api/v1/sync/psn/items/{title_id:path}/classification")
def classify_psn_item(
    title_id: str,
    payload: SteamItemClassification,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    row = db.get(PSNLibraryItem, (profile.id, title_id))
    if not row:
        raise HTTPException(404, "PlayStation library item not found")
    row.app_type = payload.app_type
    db.commit()
    return {"title_id": row.title_id, "app_type": row.app_type}


@app.post("/api/v1/sync/psn/items/{title_id:path}/match")
def match_psn_item(
    title_id: str, payload: ManualMatch, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    row = db.get(PSNLibraryItem, (profile.id, title_id))
    if not row:
        raise HTTPException(404, "PlayStation library item not found")
    return _manual_match(db, profile, row, payload.igdb_id)


@app.get("/api/v1/sync/gog/items")
def gog_items(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(GOGLibraryItem).where(GOGLibraryItem.profile_id == profile.id).order_by(GOGLibraryItem.source_title)
    ).all()
    return {"items": [_gog_item_out(row) for row in rows]}


@app.get("/api/v1/sync/gog/unmatched")
def unmatched_gog(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(GOGLibraryItem)
        .where(
            GOGLibraryItem.profile_id == profile.id,
            GOGLibraryItem.igdb_id.is_(None),
            GOGLibraryItem.app_type.in_(["game", "dlc"]),
        )
        .order_by(GOGLibraryItem.source_title)
    ).all()
    return {"items": [_gog_item_out(row) for row in rows]}


@app.patch("/api/v1/sync/gog/items/{product_id}/classification")
def classify_gog_item(
    product_id: str,
    payload: SteamItemClassification,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    row = db.get(GOGLibraryItem, (profile.id, product_id))
    if not row:
        raise HTTPException(404, "GOG library item not found")
    row.app_type = payload.app_type
    db.commit()
    return {"product_id": row.product_id, "app_type": row.app_type}


@app.post("/api/v1/sync/gog/items/{product_id}/match")
def match_gog_item(
    product_id: str, payload: ManualMatch, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    row = db.get(GOGLibraryItem, (profile.id, product_id))
    if not row:
        raise HTTPException(404, "GOG library item not found")
    return _manual_match(db, profile, row, payload.igdb_id)


# Statuses that count as "finished" even without a finish date, matched case-insensitively.
FINISHED_STATUSES = {"finished", "completed"}
# Statuses whose games are not part of the backlog: done with, one way or another, or only wished for.
CLOSED_STATUSES = FINISHED_STATUSES | {"gave up", "not gonna bother", "wishlist"}


@app.get("/api/v1/stats")
def stats(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Library statistics from the local database only, for the profile's cards (DLC has no card).

    Backlog hours add up IGDB's time to beat for games that are not finished or closed.
    Playtime is summed across stores per game, like the library cards. A game counts as finished when it
    has a finish date or sits in a status named Finished or Completed; the per-year chart uses finish dates only.
    """
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position, BoardColumn.id)
    ).all()
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile.id)
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
    ).all()
    stores_by_game = _stores_by_game(db, profile.id)
    column_names = {c.id: c.name.strip().lower() for c in columns}
    counts: dict[int, int] = {}
    minutes = {"Steam": 0, "PlayStation": 0, "GOG": 0}
    store_games = {"Steam": 0, "PlayStation": 0, "GOG": 0}
    ratings = {star: 0 for star in range(1, 6)}
    by_year: dict[int, int] = {}
    finished = perfect = played = 0
    backlog_seconds = backlog_known = backlog_unknown = 0
    top: list[tuple[int, str, BoardCard, str | None]] = []
    for card in cards:
        counts[card.column_id] = counts.get(card.column_id, 0) + 1
        stores = stores_by_game.get(card.igdb_id, [])
        total = 0
        for platform in {store["platform"] for store in stores}:
            store_games[platform] += 1
        for store in stores:
            value = store["playtime_forever"] or 0
            minutes[store["platform"]] += value
            total += value
        if total > 0:
            played += 1
            image = next((s["image_url"] for s in stores if s.get("image_url")), None)
            top.append((total, card.game.name, card, image))
        if card.finish_date or column_names.get(card.column_id) in FINISHED_STATUSES:
            finished += 1
        if not card.finish_date and column_names.get(card.column_id) not in CLOSED_STATUSES:
            estimate = beat_seconds(card.game)
            if estimate:
                backlog_seconds += estimate
                backlog_known += 1
            else:
                backlog_unknown += 1
        if card.finish_date:
            by_year[card.finish_date.year] = by_year.get(card.finish_date.year, 0) + 1
        if any(s["perfect"] for s in stores):
            perfect += 1
        if card.user_rating in ratings:
            ratings[card.user_rating] += 1
    rated = sum(ratings.values())
    top.sort(key=lambda row: (-row[0], row[1].lower()))
    return {
        "game_count": len(cards),
        "column_counts": [{"id": c.id, "name": c.name, "count": counts.get(c.id, 0)} for c in columns],
        "playtime": {
            "total_minutes": sum(minutes.values()),
            "steam_minutes": minutes["Steam"],
            "playstation_minutes": minutes["PlayStation"],
            "played_games": played,
        },
        # Games per store (a game owned on two stores counts for both); GOG has no playtime.
        "store_counts": {
            "steam": store_games["Steam"],
            "playstation": store_games["PlayStation"],
            "gog": store_games["GOG"],
        },
        "finished_count": finished,
        # Estimated hours to beat every game outside the finished/closed statuses (see CLOSED_STATUSES) that has
        # no finish date, from IGDB's main-story time; `unknown` counts such games without an estimate.
        "backlog": {"hours": round(backlog_seconds / 3600, 1), "games": backlog_known, "unknown": backlog_unknown},
        "perfect_count": perfect,
        "ratings": {
            "average": round(sum(star * n for star, n in ratings.items()) / rated, 2) if rated else None,
            "rated": rated,
            "unrated": len(cards) - rated,
            "distribution": [{"stars": star, "count": n} for star, n in ratings.items()],
        },
        # Only years that have a finish date: one mistyped year must not add thousands of empty bars.
        "finished_by_year": [{"year": year, "count": count} for year, count in sorted(by_year.items())],
        "achievements": achievement_data.stats_summary(db, profile.id),
        "top_played": [
            {
                "igdb_id": card.igdb_id,
                "name": name,
                "cover_url": card.game.cover_url or image,
                "minutes": total,
            }
            for total, name, card, image in top[:10]
        ],
    }


# ---------------------------------------------------------------------------------------------------
# export


def _download(content: str, media_type: str, filename: str) -> Response:
    return Response(
        content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@app.get("/api/v1/export.json")
def export_json(profile: Profile = Depends(current_profile), db: Session = Depends(get_db)):
    """The profile's library as a versioned JSON document. Library data only; never credentials."""
    document = build_export(db, profile)
    return _download(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n", "application/json", filename_for(profile, "json")
    )


@app.get("/api/v1/export.csv")
def export_library_csv(profile: Profile = Depends(current_profile), db: Session = Depends(get_db)):
    """One row per game; `just import-csv` reads it back (igdb_id and status columns)."""
    return _download(export_csv(build_export(db, profile)), "text/csv; charset=utf-8", filename_for(profile, "csv"))


# ---------------------------------------------------------------------------------------------------
# Frontend: serve the Vite bundle, falling back to index.html so client-side routes survive a reload.

frontend_dist = Path(settings.frontend_dist).resolve()
if (frontend_dist / "index.html").exists():

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        candidate = (frontend_dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(frontend_dist):
            # Vite fingerprints everything under assets/, so it is safe to cache forever.
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            raise HTTPException(404, "Not found")  # a missing bundle file must not masquerade as the app
        return FileResponse(frontend_dist / "index.html", headers={"Cache-Control": "no-cache"})
