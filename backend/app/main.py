from __future__ import annotations

import hmac
import json
import logging
import threading
import time
from collections.abc import Collection
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer, joinedload
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import achievements as achievement_data
from . import activity as activity_data
from . import auth as auth_module
from . import badges as badge_data
from . import completion as completion_data
from . import gog, housekeeping, igdb, nintendo, psn, ratelimit, runs
from . import progress as progress_data
from . import review as review_data
from . import together as together_data
from . import upcoming as upcoming_data
from .admin import router as admin_router
from .auth import (
    REFRESH_UPCOMING_PATH,
    ConfigError,
    current_profile,
    host_patterns,
    origin_guard,
    require_login,
    require_user,
    validate_auth_config,
)
from .auth import router as auth_router
from .board import ensure_card, is_dlc, link_item
from .config import get_settings
from .database import SessionLocal, get_db
from .export import build_export, export_csv, filename_for
from .igdb import IGDBError, add_game_by_id, add_game_by_slug, search_games
from .integrations import (
    credentials_for,
    integration_status,
    merge_credentials,
)
from .matching import suggestions
from .models import (
    BoardCard,
    BoardColumn,
    DismissedGame,
    GameRelationship,
    IGDBGame,
    Profile,
    SyncRun,
    User,
    aware,
    iso_utc,
    utcnow,
    visible_cards,
)
from .rematch import rematch_game
from .schemas import (
    AddIGDBGame,
    CardMove,
    CardsDelete,
    CardsHide,
    CardsMove,
    CardUpdate,
    ColumnCreate,
    ColumnReorder,
    ColumnUpdate,
    GoalsUpdate,
    GOGCredentials,
    ItemClassification,
    ManualMatch,
    NintendoLink,
    PSNCredentials,
    SteamCredentials,
    SteamSettings,
    UpNextUpdate,
)
from .security import CredentialError, validate_key
from .service import igdb_unavailable_message, service_status
from .steam import SteamError
from .steam import test_connection as test_steam_connection
from .stores import STORES, STORES_BY_NAME, Store
from .util import IMAGE_HOSTS, format_exception_scrubbed, https_url
from .version import __version__

logging.basicConfig(level=get_settings().log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("gamestack")
# httpx logs every request URL at INFO, and Steam puts the API key in the query string.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        validate_auth_config(get_settings())
    except ConfigError as exc:
        logger.critical("%s", exc)
        raise
    try:
        validate_key()
    except CredentialError as exc:
        logger.critical("%s. Set it to a Fernet key (or a comma-separated list, newest first).", exc)
        raise
    yield


settings = get_settings()
app = FastAPI(
    title="Gamestack",
    version=__version__,
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
    dependencies=[Depends(require_login)],
)
app.include_router(auth_router)
app.include_router(admin_router)
origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)

app.add_middleware(GZipMiddleware, minimum_size=1024)
app.middleware("http")(origin_guard)

_IMG_SRC = " ".join(["'self'", *(f"https://{host}" for host in IMAGE_HOSTS), "data:"])
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": (
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), "
        "payment=(), usb=(), interest-cohort=()"
    ),
    "Content-Security-Policy": (
        "default-src 'self'; "
        f"img-src {_IMG_SRC}; "
        "style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}
_HSTS = "max-age=31536000"


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for key, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    # request.url.scheme is https behind a proxy only when uvicorn's --proxy-headers is on (the image sets it).
    if request.url.scheme == "https" or get_settings().gamestack_hsts:
        response.headers.setdefault("Strict-Transport-Security", _HSTS)
    return response


# Outermost, so a request for any other host name (DNS rebinding) is refused before anything else runs.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=host_patterns(settings))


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
        "cover_url": https_url(game.cover_url),
        "aggregated_rating": game.aggregated_rating,
        "release_date": game.release_date.isoformat() if game.release_date else None,
        "time_to_beat": _time_to_beat(game),
    }


def _stores_by_game(
    db: Session, profile_id: int, igdb_ids: Collection[int] | None = None
) -> dict[int, list[dict[str, Any]]]:
    """Every matched item of every store of the profile, grouped by IGDB id (one query per table).
    `igdb_ids` limits it to those games; raw_data is only loaded where it is used (PlayStation ownership)."""
    stores: dict[int, list[dict[str, Any]]] = {}
    if igdb_ids is not None and not igdb_ids:
        return stores
    for store in STORES:
        model = store.model
        query = select(model).where(model.profile_id == profile_id, model.igdb_id.is_not(None))
        if igdb_ids is not None:
            query = query.where(model.igdb_id.in_(igdb_ids))
        if not store.needs_raw:
            query = query.options(defer(model.raw_data))
        for item in db.scalars(query):
            stores.setdefault(item.igdb_id, []).append(store.board_out(item))
    return stores


def _card_fields(card: BoardCard) -> dict[str, Any]:
    return {
        "notes": card.notes,
        "user_rating": card.user_rating,
        "finish_date": card.finish_date.isoformat() if card.finish_date else None,
        "target": card.target,
        "hidden": card.hidden,
        "up_next_position": card.up_next_position,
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
    lists: dict[int, list[dict[str, Any]]] = {}
    for summary in completion_data.list_summaries(db, profile_id, card_game_ids, include_hidden=True):
        lists.setdefault(summary["igdb_id"], []).append(summary)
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
                "platinum": any(s["kind"] for s in lists.get(game.igdb_id, [])),
                # A game without achievements (a store said so, no store has a list) counts as platinumed: 100%.
                "no_achievements": any(s["no_achievements"] for s in lists.get(game.igdb_id, [])),
                "achievement_percent": max(
                    (
                        completion_data.percent_of(s)
                        for s in lists.get(game.igdb_id, [])
                        if completion_data.has_progress(s)
                    ),
                    default=None,
                ),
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


def _run_out(run: SyncRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "platform": run.platform,
        "status": run.status,
        "started_at": iso_utc(run.started_at),
        "finished_at": iso_utc(run.finished_at),
        "summary": run.summary or {},
        "error_message": run.error_message,
        "progress": {"stage": run.progress_stage, "done": run.progress_done, "total": run.progress_total},
    }


# ---------------------------------------------------------------------------------------------------
# automatic sync: any request for a profile refreshes stores whose last sync is older than AUTO_SYNC_HOURS

AUTO_SYNC_CHECK_EVERY = 300  # seconds; how often one process looks at the database for a given profile
_auto_sync_checked: dict[int, float] = {}  # profile id -> when this process may look again (time.monotonic)
_throttle_lock = threading.Lock()


def _throttle(bucket: dict[int, float], profile_id: int, seconds: float) -> bool:
    """True, and the next `seconds` are closed, when the profile's turn in this bucket has come; else False."""
    now = time.monotonic()
    with _throttle_lock:
        if bucket.get(profile_id, 0) > now:
            return False
        bucket[profile_id] = now + seconds
        return True


def _syncing_platforms(db: Session, profile_id: int) -> list[str]:
    """Platforms with a queued or running sync, in the order they are listed in the UI."""
    platforms = set(
        db.scalars(
            select(SyncRun.platform).where(SyncRun.profile_id == profile_id, SyncRun.status.in_(["queued", "running"]))
        )
    )
    return [store.name for store in STORES if store.name in platforms]


def maybe_auto_sync(profile: Profile, db: Session) -> list[str]:
    """queue_due_syncs, looked at no more than once per AUTO_SYNC_CHECK_EVERY seconds for a profile."""
    if get_settings().auto_sync_hours <= 0 or not _throttle(_auto_sync_checked, profile.id, AUTO_SYNC_CHECK_EVERY):
        return []
    return queue_due_syncs(profile, db)


def queue_due_syncs(profile: Profile, db: Session, just_linked: str | None = None) -> list[str]:
    """Queue a sync for each connected store whose last sync started more than AUTO_SYNC_HOURS ago.

    Failed runs count too, so a broken connection is retried once a day rather than on every request. A store that
    needs reconnecting is not "configured", so it is skipped. The store named by `just_linked` is queued whatever its
    last run, as the person has just reconnected it. Returns the platforms that were queued. Never raises:
    this must not break the request it rides on.
    """
    hours = get_settings().auto_sync_hours
    queued: list[str] = []
    if hours <= 0 or not igdb.is_configured():  # without IGDB every sync would fail at the matching step
        return queued
    try:
        status = integration_status(db, profile.id)
        cutoff = utcnow() - timedelta(hours=hours)
        for store in STORES:
            if not status[store.name]["configured"]:
                continue
            last = db.scalar(
                select(func.max(SyncRun.started_at)).where(
                    SyncRun.profile_id == profile.id, SyncRun.platform == store.name
                )
            )
            if store.name != just_linked and last is not None and aware(last) > cutoff:
                continue
            try:
                _start_sync(profile, db, store)
                queued.append(store.name)
            except HTTPException:
                pass  # one is already running
    except Exception:
        db.rollback()
        logger.error("Automatic sync check failed for profile %s\n%s", profile.id, format_exception_scrubbed())
    return queued


def sync_after_sign_in(user_id: int, just_linked: str | None = None) -> None:
    """Right after a sign-in: queue the syncs of the overdue stores (the web page then drives them, step by step) and
    clean up expired rows. Only quick inserts; never raises."""
    try:
        with SessionLocal() as db:
            profile = db.scalar(select(Profile).where(Profile.user_id == user_id))
            if profile is not None:
                queue_due_syncs(profile, db, just_linked)
            housekeeping.run(db)
    except Exception:
        logger.error("Sync check after sign-in failed for user %s\n%s", user_id, format_exception_scrubbed())


auth_module.after_sign_in = sync_after_sign_in


def active_profile(profile: Profile = Depends(current_profile), db: Session = Depends(get_db)) -> Profile:
    """The chosen profile, plus a cheap check that queues any overdue store syncs."""
    maybe_auto_sync(profile, db)
    return profile


# ---------------------------------------------------------------------------------------------------
# health (open, so orchestrator probes work)


@app.get("/api/v1/health")
def health():
    return {"ok": True, "version": __version__}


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
def get_board(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position, BoardColumn.id)
    ).all()
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile.id)
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        .order_by(BoardCard.column_id, BoardCard.position, BoardCard.id)
    ).all()
    cards_by_column: dict[int, list[dict[str, Any]]] = {column.id: [] for column in columns}
    hidden: list[dict[str, Any]] = []
    for card, out in zip(cards, _cards_out(db, profile.id, cards)):
        if not out:
            continue
        if card.hidden:  # kept apart, so nothing that reads the columns can see a hidden game
            hidden.append({**out, "column_id": card.column_id})
        else:
            cards_by_column.setdefault(card.column_id, []).append(out)
    return {
        "columns": [
            {"id": c.id, "name": c.name, "position": c.position, "cards": cards_by_column.get(c.id, [])}
            for c in columns
        ],
        # Hidden games (each with the column_id of the status it keeps), for the Library's Hidden tab only.
        "hidden": hidden,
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


def _stamp_finish_date(cards: list[BoardCard], target: BoardColumn, today: date | None) -> list[int]:
    """Moving into Finished or Completed sets a missing finish date to the client's local day. A date that is
    already set stays, and moving out of the status never clears it."""
    if target.name.strip().lower() not in progress_data.FINISHED_STATUSES:
        return []
    stamped = [card for card in cards if card.finish_date is None and card.column_id != target.id]
    for card in stamped:
        card.finish_date = today or datetime.now(timezone.utc).date()
    return [card.id for card in stamped]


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
    finish_date_set = _stamp_finish_date([card], target, payload.today)
    card.column_id = target.id
    for index, item in enumerate(target_cards, 1):
        item.position = index * 1024
    db.flush()
    if origin_id != target.id:
        _reindex(db, profile.id, origin_id)
    db.commit()
    full = _cards_out(db, profile.id, [card])[0]
    return {
        "ok": True,
        "card_id": card.id,
        "column_id": card.column_id,
        "position": card.position,
        "card": full,
        "finish_date_set": finish_date_set,
    }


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
    finish_date_set = _stamp_finish_date(cards, target, payload.today)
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
        "finish_date_set": finish_date_set,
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
        dismissed.target = card.target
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


@app.post("/api/v1/cards/hidden")
def set_cards_hidden(payload: CardsHide, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Hide or unhide several cards. A hidden card keeps its status and position. All of them change or none does."""
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    cards = db.scalars(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))).all()
    if len(cards) != len(ids):  # another profile's card looks like a missing one
        raise HTTPException(404, "Card not found")
    for card in cards:
        card.hidden = payload.hidden
        if payload.hidden:
            card.up_next_position = None
    db.commit()
    return {"ok": True, "hidden": payload.hidden, "card_ids": ids}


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
    if card.hidden:
        card.up_next_position = None
    db.commit()
    return {"id": card.id, **_card_fields(card)}


# ---------------------------------------------------------------------------------------------------
# Up Next queue

UP_NEXT_LIMIT = 5


def _up_next_out(db: Session, profile_id: int) -> dict[str, Any]:
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile_id, BoardCard.up_next_position.is_not(None), BoardCard.hidden.is_(False))
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        .order_by(BoardCard.up_next_position, BoardCard.id)
    ).all()
    return {"cards": [out for out in _cards_out(db, profile_id, list(cards)) if out]}


@app.get("/api/v1/up-next")
def get_up_next(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return _up_next_out(db, profile.id)


@app.put("/api/v1/up-next")
def set_up_next(payload: UpNextUpdate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Replace the queue with these cards, in this order (at most 5, none hidden). Cards left out are unpinned."""
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    if len(ids) > UP_NEXT_LIMIT:
        raise HTTPException(400, f"Up Next holds at most {UP_NEXT_LIMIT} games")
    db.execute(select(Profile.id).where(Profile.id == profile.id).with_for_update())
    owned = {
        card.id: card
        for card in db.scalars(
            select(BoardCard).where(
                BoardCard.profile_id == profile.id, BoardCard.hidden.is_(False), BoardCard.id.in_(ids)
            )
        )
    }
    if len(owned) != len(ids):
        raise HTTPException(404, "Card not found")
    db.execute(
        update(BoardCard)
        .where(BoardCard.profile_id == profile.id, BoardCard.up_next_position.is_not(None))
        .values(up_next_position=None)
    )
    db.expire_all()
    for index, card_id in enumerate(ids, 1):
        owned[card_id].up_next_position = index
    db.commit()
    return _up_next_out(db, profile.id)


# ---------------------------------------------------------------------------------------------------
# IGDB catalog


@app.get("/api/v1/igdb/search", dependencies=[Depends(ratelimit.IGDB)])
def igdb_search(
    q: str = Query(min_length=1, max_length=200),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    unavailable = igdb_unavailable_message(db, profile)
    if unavailable:
        raise HTTPException(503, unavailable)
    try:
        records = search_games(db, q.strip())
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc
    output = []
    for record in records:
        if not record.get("id") or not record.get("name"):
            continue
        cover = record.get("cover") or {}
        cover_url = https_url(cover.get("url") if isinstance(cover, dict) else None)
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


@app.post("/api/v1/games", status_code=201, dependencies=[Depends(ratelimit.IGDB)])
def add_game(payload: AddIGDBGame, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    try:
        game = add_game_by_id(db, payload.igdb_id)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc
    if payload.column_id is not None:
        column = db.get(BoardColumn, payload.column_id)
        if not column or column.profile_id != profile.id:
            raise HTTPException(status_code=400, detail="Choose a valid board column")
    card = ensure_card(db, profile.id, game, payload.column_id, explicit=True)
    column = db.get(BoardColumn, card.column_id) if card else None
    db.commit()
    return {
        "game": _game_summary(game),
        "card_id": card.id if card else None,
        "column": {"id": column.id, "name": column.name} if column else None,
        "is_dlc": is_dlc(game),
    }


@app.get("/api/v1/games/{igdb_id}")
def get_game_detail(igdb_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    game = db.get(IGDBGame, igdb_id)
    if not game:
        raise HTTPException(404, "IGDB game not found; add it through IGDB search or ID first")
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.igdb_id == igdb_id))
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
        "stores": [
            store.board_out(item, detailed=True)
            for store in STORES
            for item in db.scalars(
                select(store.model).where(store.model.profile_id == profile.id, store.model.igdb_id == igdb_id)
            )
        ],
        "dlc": [_game_summary(item) for item in dlc_games],
    }


@app.post("/api/v1/games/{igdb_id}/match", dependencies=[Depends(ratelimit.IGDB)])
def change_game_match(
    igdb_id: int, payload: ManualMatch, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    """The game is not the one the library has: move its store items and card to the chosen IGDB game."""
    card = db.scalar(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.igdb_id == igdb_id))
    if card is None and not any(
        db.scalar(select(store.model).where(store.model.profile_id == profile.id, store.model.igdb_id == igdb_id))
        for store in STORES
    ):
        raise HTTPException(404, "Game not found in your library")
    game = _resolve_game(db, payload)
    if is_dlc(game):
        raise HTTPException(400, "That IGDB entry is DLC or an expansion. Choose its main game.")
    new_card = rematch_game(db, profile.id, igdb_id, game)
    db.commit()
    return {"game": _game_summary(game), "card_id": new_card.id if new_card else None}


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


@app.get("/api/v1/upcoming", dependencies=[Depends(ratelimit.IGDB)])
def get_upcoming(
    today: date | None = Query(None, description="The client's local date, YYYY-MM-DD"),
    platforms: str | None = Query(None, description="Comma-separated platform keys; default: the connected stores'"),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    unavailable = igdb_unavailable_message(db, profile)
    if unavailable:
        raise HTTPException(503, unavailable)
    try:
        platform_keys = upcoming_data.parse_platform_keys(platforms)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        return upcoming_data.upcoming(db, profile.id, today, platform_keys)
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post(REFRESH_UPCOMING_PATH)
def refresh_upcoming(request: Request, db: Session = Depends(get_db)):
    secret = get_settings().cron_secret
    if not secret:
        raise HTTPException(503, "CRON_SECRET is not set")
    if not hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Unauthorized")
    if not igdb.is_configured():
        raise HTTPException(503, "IGDB is not set up")
    started = time.monotonic()
    try:
        counts = upcoming_data.refresh_cache(db)
    except IGDBError as exc:
        logger.warning("Upcoming refresh failed: %s", exc)
        raise HTTPException(502, str(exc)) from exc
    counts["seconds"] = round(time.monotonic() - started, 1)
    logger.info("Upcoming refreshed: %s", counts)
    return counts


@app.get("/api/v1/out-now")
def get_out_now(
    today: date | None = Query(None, description="The client's local date, YYYY-MM-DD"),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    ids = upcoming_data.out_now_card_ids(db, profile.id, today)
    cards = {
        card.id: card
        for card in db.scalars(
            select(BoardCard)
            .where(BoardCard.id.in_(ids))
            .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        )
    }
    return {"cards": [out for out in _cards_out(db, profile.id, [cards[i] for i in ids]) if out]}


@app.get("/api/v1/people")
def get_people(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return {"people": together_data.people_of(db, profile)}


@app.get("/api/v1/together")
def get_together(
    people: str = Query("", description="Comma-separated person ids from /people; default: the caller"),
    multiplayer: bool = Query(False, description="Only games known to be multiplayer"),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    ids = [int(part) for part in people.split(",") if part.strip().isdigit()]
    return together_data.together(db, profile, ids, multiplayer)


@app.get("/api/v1/completion")
def get_completion(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Trophy case, almost there, quick wins and pace (see docs/API.md)."""
    return progress_data.completion(db, profile)


@app.get("/api/v1/goals")
def get_goals(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return progress_data.goals(db, profile)


@app.put("/api/v1/goals")
def set_goals(payload: GoalsUpdate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    profile.goal_finished_per_year = payload.goal_finished_per_year
    profile.goal_platinums_per_year = payload.goal_platinums_per_year
    db.commit()
    return progress_data.goals(db, profile)


@app.get("/api/v1/badges")
def get_badges(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return badge_data.badges(db, profile.id)


@app.get("/api/v1/achievements/recent")
def recent_achievements(
    limit: int = Query(50, ge=1, le=achievement_data.MAX_RECENT),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    """The profile's latest unlocks across its library, newest first."""
    return {"unlocks": achievement_data.recent_unlocks(db, profile.id, limit)}


# ---------------------------------------------------------------------------------------------------
# integrations (store connections are per profile; IGDB and the Steam key are server-wide, set in the environment)


@app.get("/api/v1/integrations")
def get_integrations(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    # Presence and masked ids only; a secret is never returned.
    return {**integration_status(db, profile.id), "service": service_status(db, profile)}


@app.put("/api/v1/integrations/steam", dependencies=[Depends(ratelimit.STORE_ACTION)])
def set_steam_id(payload: SteamCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Only for GAMESTACK_AUTH=none, where no sign-in can link a Steam account: type the SteamID64 here."""
    if profile.user_id is not None:
        raise HTTPException(409, "Link Steam on the Account page")
    steam_id = (payload.steam_id or "").strip()
    if not steam_id:
        raise HTTPException(400, "Enter a SteamID64")
    merge_credentials(db, profile.id, "steam", {"steam_id": steam_id})
    return {"configured": bool(get_settings().steam_api_key), "steam_id_hint": "••••" + steam_id[-4:]}


@app.put("/api/v1/integrations/steam/settings")
def set_steam_settings(
    payload: SteamSettings, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    """Per-profile Steam options. Only the fields sent change; credentials are left as they are."""
    if payload.import_wishlist is not None:
        merge_credentials(db, profile.id, "steam", {"import_wishlist": payload.import_wishlist})
    return {"import_wishlist": credentials_for(db, profile.id, "steam")["import_wishlist"]}


@app.post("/api/v1/integrations/steam/test", dependencies=[Depends(ratelimit.STORE_ACTION)])
def test_steam(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    try:
        return test_steam_connection(db, profile.id)
    except SteamError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.put("/api/v1/integrations/psn", dependencies=[Depends(ratelimit.STORE_ACTION)])
def set_psn_credentials(
    payload: PSNCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    try:
        npsso = psn.parse_npsso(payload.npsso)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return psn.connect(db, profile.id, npsso)
    except psn.PSNLinkConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except psn.PSNError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/v1/integrations/psn/test", dependencies=[Depends(ratelimit.STORE_ACTION)])
def test_psn(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    if not integration_status(db, profile.id)["psn"]["configured"]:
        raise HTTPException(409, "Connect PlayStation first")
    try:
        return psn.test_connection(db, profile.id)
    except psn.PSNError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/v1/integrations/psn", status_code=204)
def disconnect_psn(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    psn.disconnect(db, profile.id)


@app.put("/api/v1/integrations/gog", dependencies=[Depends(ratelimit.STORE_ACTION)])
def set_gog_credentials(
    payload: GOGCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    try:
        code = gog.parse_code(payload.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return gog.connect(db, profile.id, code)
    except gog.GOGLinkConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except gog.GOGError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.post("/api/v1/integrations/gog/test", dependencies=[Depends(ratelimit.STORE_ACTION)])
def test_gog(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    if not integration_status(db, profile.id)["gog"]["configured"]:
        raise HTTPException(409, "Connect GOG first")
    try:
        return gog.test_connection(db, profile.id)
    except gog.GOGError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/v1/integrations/gog", status_code=204)
def disconnect_gog(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    gog.disconnect(db, profile.id)


@app.get("/api/v1/integrations/nintendo/login", dependencies=[Depends(ratelimit.STORE_ACTION)])
def nintendo_login(profile: Profile = Depends(active_profile)):
    return {"login_url": nintendo.start_login(profile.id)}


@app.put("/api/v1/integrations/nintendo", dependencies=[Depends(ratelimit.STORE_ACTION)])
def set_nintendo_link(payload: NintendoLink, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    try:
        return nintendo.connect(db, profile.id, payload.link)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except nintendo.NintendoLinkConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except nintendo.NintendoError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.delete("/api/v1/integrations/nintendo", status_code=204)
def disconnect_nintendo(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    nintendo.disconnect(db, profile.id)


# ---------------------------------------------------------------------------------------------------
# sync


def _start_sync(profile: Profile, db: Session, store: Store) -> dict[str, Any]:
    """Queue a sync for one store. The database allows one queued or running run per profile and store."""
    if not integration_status(db, profile.id)[store.name]["configured"]:
        raise HTTPException(409, store.not_configured)
    runs.fail_stale_runs(db, profile.id)
    run = SyncRun(profile_id=profile.id, platform=store.name, status="queued", summary={})
    db.add(run)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, f"A {store.label} sync is already in progress") from exc
    return {"id": run.id, "status": run.status}


def _recent_runs(db: Session, profile: Profile, limit: int = 20) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SyncRun)
        .where(SyncRun.profile_id == profile.id)
        .order_by(SyncRun.id.desc())
        .limit(limit)
        .execution_options(populate_existing=True)
    ).all()
    return [_run_out(run) for run in rows]


@app.get("/api/v1/sync/runs")
def list_sync_runs(
    limit: int = Query(default=20, ge=1, le=100),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    return {"runs": _recent_runs(db, profile, limit)}


@app.post("/api/v1/sync/step")
def sync_step(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    """Drive the profile's next unattended sync for a few seconds. The web page calls this while `pending` is true."""
    claimed = runs.claim(db, profile.id)
    if claimed:
        runs.advance(db, claimed.run_id, claimed.token, runs.SYNC_STEP_SECONDS)
    else:
        housekeeping.run(db)
    return {
        "runs": _recent_runs(db, profile),
        "advanced": claimed.run_id if claimed else None,
        "pending": bool(_syncing_platforms(db, profile.id)),
    }


@app.get("/api/v1/sync/runs/{run_id}")
def get_sync_run(run_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return _run_out(_owned_or_404(db, SyncRun, run_id, profile, "Sync run"))


@app.post("/api/v1/sync/{store}", status_code=202, dependencies=[Depends(ratelimit.STORE_ACTION)])
def start_sync(store: str, profile: Profile = Depends(current_profile), db: Session = Depends(get_db)):
    return _start_sync(profile, db, _store_or_404(store))


def _store_or_404(name: str) -> Store:
    store = STORES_BY_NAME.get(name)
    if store is None:
        raise HTTPException(404, "Unknown store")
    return store


def _item_or_404(db: Session, profile: Profile, store: Store, key: str):
    row = db.get(store.model, (profile.id, key))
    if not row:
        raise HTTPException(404, f"{store.item_label} not found")
    return row


@app.get("/api/v1/sync/{store}/items")
def store_items(store: str, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    store = _store_or_404(store)
    rows = db.scalars(
        select(store.model).where(store.model.profile_id == profile.id).order_by(store.model.source_title)
    ).all()
    return {"items": [store.item_out(row) for row in rows]}


@app.get("/api/v1/sync/{store}/unmatched")
def store_unmatched(store: str, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    store = _store_or_404(store)
    rows = db.scalars(
        select(store.model)
        .where(store.model.profile_id == profile.id, store.unmatched())
        .order_by(store.model.source_title)
    ).all()
    return {"items": [store.unmatched_out(row) for row in rows]}


# PlayStation title ids look like "concept:123", so item keys take the rest of the path (the client may also
# percent-encode them).
@app.get("/api/v1/sync/psn/items/{title_id:path}/candidates")
def psn_candidates(title_id: str, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    row = _item_or_404(db, profile, STORES_BY_NAME["psn"], title_id)
    try:
        return {"candidates": suggestions(db, row.source_title, psn.igdb_platforms(row))}
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.patch("/api/v1/sync/{store}/items/{key:path}/classification")
def classify_store_item(
    store: str,
    key: str,
    payload: ItemClassification,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    store = _store_or_404(store)
    row = _item_or_404(db, profile, store, key)
    row.app_type = payload.app_type
    db.commit()
    return {store.key: getattr(row, store.key), "app_type": row.app_type}


def _resolve_game(db: Session, payload: ManualMatch) -> IGDBGame:
    try:
        ref = payload.ref
        return add_game_by_id(db, ref) if isinstance(ref, int) else add_game_by_slug(db, ref)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc


@app.post("/api/v1/sync/{store}/items/{key:path}/match", dependencies=[Depends(ratelimit.IGDB)])
def match_store_item(
    store: str,
    key: str,
    payload: ManualMatch,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    row = _item_or_404(db, profile, _store_or_404(store), key)
    game = _resolve_game(db, payload)
    link_item(db, row, game, "manual")
    # Owned games default to Owned; an existing card keeps its placement.
    ensure_card(db, profile.id, game, default_column="owned", explicit=True)
    db.commit()
    return {"matched": True, "game": _game_summary(game)}


# Which columns count as finished or closed (and the backlog definition) lives in progress.py, shared with Progress.
FINISHED_STATUSES = progress_data.FINISHED_STATUSES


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
        .where(visible_cards(profile.id))
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
    ).all()
    stores_by_game = _stores_by_game(db, profile.id)
    without_achievements = completion_data.no_achievement_games(db, profile.id)
    column_names = {c.id: c.name.strip().lower() for c in columns}
    counts: dict[int, int] = {}
    minutes = {store.label: 0 for store in STORES}
    store_games = {store.label: 0 for store in STORES}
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
        if progress_data.in_backlog(card.finish_date, card.target, card.column_id, column_names):  # endless: no ending
            estimate = beat_seconds(card.game)
            if estimate:
                backlog_seconds += estimate
                backlog_known += 1
            else:
                backlog_unknown += 1
        if card.finish_date:
            by_year[card.finish_date.year] = by_year.get(card.finish_date.year, 0) + 1
        if any(s["perfect"] for s in stores) or card.igdb_id in without_achievements:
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
            "nintendo_minutes": minutes["Nintendo"],
            "xbox_minutes": minutes["Xbox"],
            "played_games": played,
        },
        # Games per store (a game owned on two stores counts for both); GOG has no playtime.
        "store_counts": {
            "steam": store_games["Steam"],
            "playstation": store_games["PlayStation"],
            "gog": store_games["GOG"],
            "nintendo": store_games["Nintendo"],
            "xbox": store_games["Xbox"],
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
                "cover_url": https_url(card.game.cover_url) or image,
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
def export_json(
    profile: Profile = Depends(current_profile),
    user: User | None = Depends(require_user),
    db: Session = Depends(get_db),
):
    """The library as a versioned JSON document. Library data only; never credentials."""
    document = build_export(db, profile)
    return _download(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n",
        "application/json",
        filename_for(user and user.display_name, "json"),
    )


@app.get("/api/v1/export.csv")
def export_library_csv(
    profile: Profile = Depends(current_profile),
    user: User | None = Depends(require_user),
    db: Session = Depends(get_db),
):
    """One row per game; `just import-csv` reads it back (igdb_id and status columns)."""
    return _download(
        export_csv(build_export(db, profile)),
        "text/csv; charset=utf-8",
        filename_for(user and user.display_name, "csv"),
    )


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
