from __future__ import annotations

import hmac
import json
import logging
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer, joinedload
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Route

from . import achievements as achievement_data
from . import activity as activity_data
from . import auth as auth_module
from . import badges as badge_data
from . import deals, gog, housekeeping, igdb, library, nintendo, oauth_server, psn, purge, ratelimit, runs
from . import play_next as play_next_data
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
from .igdb import IGDBError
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
    IGDBGame,
    Profile,
    SyncRun,
    User,
    aware,
    iso_utc,
    utcnow,
)
from .schemas import (
    AddIGDBGame,
    CardMove,
    CardsClearFinishDate,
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
from .steam import SteamError, persona_name
from .steam import test_connection as test_steam_connection
from .stores import STORES, STORES_BY_NAME, Store
from .util import IMAGE_HOSTS, format_exception_scrubbed
from .version import __version__

logging.basicConfig(level=get_settings().log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("gamestack")
logging.getLogger("app.runs").setLevel(get_settings().log_level)

for _noisy in ("httpx", "httpcore", "mcp.server.streamable_http_manager"):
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
ClientToday = Annotated[date | None, Query(description="The client's local date, YYYY-MM-DD")]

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
app.include_router(oauth_server.api_router)
app.router.routes.extend(oauth_server.routes)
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

    if request.url.scheme == "https" or get_settings().gamestack_hsts:
        response.headers.setdefault("Strict-Transport-Security", _HSTS)
    return response


app.add_middleware(TrustedHostMiddleware, allowed_hosts=host_patterns(settings))


@app.exception_handler(CredentialError)
async def credential_error(_: Request, exc: CredentialError):
    return JSONResponse({"detail": str(exc)}, status_code=503)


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


AUTO_SYNC_CHECK_EVERY = 300
REFRESH_DEADLINE_SECONDS = 240
_auto_sync_checked: dict[int, float] = {}
_throttle_lock = threading.Lock()


def _throttle(bucket: dict[int, float], profile_id: int, seconds: float) -> bool:
    now = time.monotonic()
    with _throttle_lock:
        if bucket.get(profile_id, 0) > now:
            return False
        bucket[profile_id] = now + seconds
        return True


def _syncing_platforms(db: Session, profile_id: int) -> list[str]:
    platforms = set(
        db.scalars(
            select(SyncRun.platform).where(SyncRun.profile_id == profile_id, SyncRun.status.in_(["queued", "running"]))
        )
    )
    return [store.name for store in STORES if store.name in platforms]


def maybe_auto_sync(profile: Profile, db: Session) -> list[str]:
    if get_settings().auto_sync_hours <= 0 or not _throttle(_auto_sync_checked, profile.id, AUTO_SYNC_CHECK_EVERY):
        return []
    return queue_due_syncs(profile, db)


def queue_due_syncs(profile: Profile, db: Session, just_linked: str | None = None) -> list[str]:
    hours = get_settings().auto_sync_hours
    queued: list[str] = []
    if hours <= 0 or not igdb.is_configured():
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
                pass
    except Exception:
        db.rollback()
        logger.error("Automatic sync check failed for profile %s\n%s", profile.id, format_exception_scrubbed())
    return queued


def sync_after_sign_in(user_id: int, just_linked: str | None = None) -> None:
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
    maybe_auto_sync(profile, db)
    return profile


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


@app.get("/api/v1/board")
def get_board(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    columns = library.columns_of(db, profile.id)
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.profile_id == profile.id)
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        .order_by(BoardCard.column_id, BoardCard.position, BoardCard.id)
    ).all()
    cards_by_column: dict[int, list[dict[str, Any]]] = {column.id: [] for column in columns}
    hidden: list[dict[str, Any]] = []
    for card, out in zip(cards, library.cards_out(db, profile.id, cards)):
        if not out:
            continue
        if card.hidden:
            hidden.append({**out, "column_id": card.column_id})
        else:
            cards_by_column.setdefault(card.column_id, []).append(out)
    return {
        "columns": [
            {"id": c.id, "name": c.name, "position": c.position, "cards": cards_by_column.get(c.id, [])}
            for c in columns
        ],
        "hidden": hidden,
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
    column = library.owned_or_404(db, BoardColumn, column_id, profile, "Column")
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Column name cannot be empty")
    column.name = name
    db.commit()
    return {"id": column.id, "name": column.name, "position": column.position}


@app.delete("/api/v1/columns/{column_id}", status_code=204)
def delete_column(column_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    column = library.owned_or_404(db, BoardColumn, column_id, profile, "Column")
    if (db.scalar(select(func.count(BoardColumn.id)).where(BoardColumn.profile_id == profile.id)) or 0) < 2:
        raise HTTPException(409, "The board must keep at least one column")
    if db.scalar(select(BoardCard.id).where(BoardCard.column_id == column_id).limit(1)):
        raise HTTPException(409, "Move or remove the column's cards before deleting it")
    db.delete(column)
    db.commit()


@app.put("/api/v1/columns/order")
def reorder_columns(payload: ColumnReorder, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    library.lock_library(db, profile.id)
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position)
    ).all()
    by_id = {column.id: column for column in columns}
    if len(payload.column_ids) != len(columns) or set(payload.column_ids) != set(by_id):
        raise HTTPException(400, "column_ids must contain every board column exactly once")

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
    library.lock_library(db, profile.id)
    card = library.owned_or_404(db, BoardCard, card_id, profile, "Card")
    target = library.owned_or_404(db, BoardColumn, payload.target_column_id, profile, "Target column")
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
    finish_date_set = library.finish_cards([card], target, payload.stamp_finish, payload.today)
    card.column_id = target.id
    for index, item in enumerate(target_cards, 1):
        item.position = index * 1024
    db.flush()
    if origin_id != target.id:
        library.reindex(db, profile.id, origin_id)
    db.commit()
    full = library.cards_out(db, profile.id, [card])[0]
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
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    library.lock_library(db, profile.id)
    target = library.owned_or_404(db, BoardColumn, payload.target_column_id, profile, "Target column")
    found = {
        card.id: card
        for card in db.scalars(
            select(BoardCard)
            .where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))
            .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        )
    }
    if len(found) != len(ids):
        raise HTTPException(404, "Card not found")
    cards = [found[card_id] for card_id in ids]
    previous, finish_date_set = library.move_cards(db, profile.id, cards, target, payload.stamp_finish, payload.today)
    db.commit()
    return {
        "ok": True,
        "column_id": target.id,
        "previous": previous,
        "finish_date_set": finish_date_set,
        "cards": library.cards_out(db, profile.id, cards),
    }


def _remove_cards(db: Session, profile_id: int, cards: list[BoardCard]) -> None:
    columns = {card.column_id for card in cards}
    for card in cards:
        dismissed = db.get(DismissedGame, (profile_id, card.igdb_id))
        if dismissed is None:
            dismissed = DismissedGame(profile_id=profile_id, igdb_id=card.igdb_id)
            db.add(dismissed)
        dismissed.notes, dismissed.user_rating, dismissed.finish_date = card.notes, card.user_rating, card.finish_date
        dismissed.target, dismissed.target_price_cents = card.target, card.target_price_cents
        dismissed.dismissed_at = datetime.now(timezone.utc)
        dismissed.added_at = card.created_at
        dismissed.added_by_sync = card.added_by_sync
        db.delete(card)
    db.flush()
    for column_id in columns:
        library.reindex(db, profile_id, column_id)
    db.commit()


@app.post("/api/v1/cards/delete", status_code=204)
def delete_cards(payload: CardsDelete, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    library.lock_library(db, profile.id)
    cards = db.scalars(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))).all()
    if len(cards) != len(ids):
        raise HTTPException(404, "Card not found")
    _remove_cards(db, profile.id, list(cards))
    return Response(status_code=204)


@app.delete("/api/v1/cards/{card_id}", status_code=204)
def delete_card(card_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    library.lock_library(db, profile.id)
    card = library.owned_or_404(db, BoardCard, card_id, profile, "Card")
    _remove_cards(db, profile.id, [card])
    return Response(status_code=204)


@app.post("/api/v1/cards/clear-finish-date")
def clear_finish_dates(
    payload: CardsClearFinishDate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    library.lock_library(db, profile.id)
    cards = db.scalars(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))).all()
    for card in cards:
        card.finish_date = None
    db.commit()
    return {"ok": True, "card_ids": [card.id for card in cards]}


@app.post("/api/v1/cards/hidden")
def set_cards_hidden(payload: CardsHide, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    ids = payload.card_ids
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "card_ids must not repeat a card")
    library.lock_library(db, profile.id)
    cards = db.scalars(select(BoardCard).where(BoardCard.profile_id == profile.id, BoardCard.id.in_(ids))).all()
    if len(cards) != len(ids):
        raise HTTPException(404, "Card not found")
    library.set_hidden(cards, payload.hidden)
    db.commit()
    return {"ok": True, "hidden": payload.hidden, "card_ids": ids}


@app.patch("/api/v1/cards/{card_id}")
def update_card(
    card_id: int, payload: CardUpdate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    card = library.owned_or_404(db, BoardCard, card_id, profile, "Card")
    library.update_card(card, {field: getattr(payload, field) for field in payload.model_fields_set})
    db.commit()
    return library.card_state(db, card)


@app.get("/api/v1/up-next")
def get_up_next(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return library.up_next_out(db, profile.id)


@app.put("/api/v1/up-next")
def set_up_next(payload: UpNextUpdate, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    library.set_up_next(db, profile.id, payload.card_ids)
    db.commit()
    return library.up_next_out(db, profile.id)


@app.get("/api/v1/igdb/search", dependencies=[Depends(ratelimit.IGDB)])
def igdb_search(
    q: str = Query(min_length=1, max_length=200),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    unavailable = igdb_unavailable_message(db, profile)
    if unavailable:
        raise HTTPException(503, unavailable)
    found = library.search_igdb(db, q)
    return {"results": [{k: v for k, v in game.items() if k != "release_date"} for game in found]}


@app.post("/api/v1/games", status_code=201)
def add_game(
    payload: AddIGDBGame,
    request: Request,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    if db.get(IGDBGame, payload.igdb_id) is None:
        ratelimit.IGDB(request)
    game, card, column = library.add_game(db, profile.id, payload.igdb_id, payload.column_id, payload.restore)
    db.commit()
    return {
        "game": library.game_summary(game),
        "card_id": card.id if card else None,
        "column": {"id": column.id, "name": column.name} if column else None,
        "is_dlc": is_dlc(game),
    }


@app.get("/api/v1/games/{igdb_id}")
def get_game_detail(igdb_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return library.game_detail(db, profile.id, igdb_id)


@app.post("/api/v1/games/{igdb_id}/match", dependencies=[Depends(ratelimit.IGDB)])
def change_game_match(
    igdb_id: int, payload: ManualMatch, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
    game, new_card = library.change_match(db, profile.id, igdb_id, payload)
    db.commit()
    return {"game": library.game_summary(game), "card_id": new_card.id if new_card else None}


@app.get("/api/v1/games/{igdb_id}/achievements")
def get_game_achievements(
    igdb_id: int,
    reveal: bool = Query(False),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    if not db.get(IGDBGame, igdb_id):
        raise HTTPException(404, "IGDB game not found")
    return achievement_data.game_achievements(db, profile.id, igdb_id, reveal=reveal)


@app.get("/api/v1/games/{igdb_id}/activity")
def get_game_activity(igdb_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    if not db.get(IGDBGame, igdb_id):
        raise HTTPException(404, "IGDB game not found")
    return {"igdb_id": igdb_id, "playtime_history": activity_data.game_history(db, profile.id, igdb_id)}


@app.get("/api/v1/activity")
def get_activity(
    days: int = Query(activity_data.DEFAULT_DAYS, ge=1, le=activity_data.MAX_DAYS),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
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
    today: ClientToday = None,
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
    upcoming_error = None
    counts: dict[str, Any] = {}
    try:
        counts = upcoming_data.refresh_cache(db)
    except Exception as exc:
        db.rollback()
        logger.warning("Upcoming refresh failed: %s", type(exc).__name__)
        upcoming_error = exc
    try:
        counts["prices"] = deals.refresh(db, started + REFRESH_DEADLINE_SECONDS)
    except Exception:
        db.rollback()
        logger.error("Price refresh failed\n%s", format_exception_scrubbed())
        counts["prices"] = None
    if isinstance(upcoming_error, IGDBError):
        raise HTTPException(502, str(upcoming_error)) from upcoming_error
    if upcoming_error:
        raise upcoming_error
    counts["seconds"] = round(time.monotonic() - started, 1)
    logger.info("Upcoming refreshed: %s", counts)
    return counts


@app.get("/api/v1/out-now")
def get_out_now(
    today: ClientToday = None,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    return {"cards": library.out_now_cards(db, profile.id, today)}


@app.get("/api/v1/on-sale")
def get_on_sale(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return {"cards": library.on_sale_cards(db, profile.id)}


@app.get("/api/v1/play-next")
def get_play_next(
    today: ClientToday = None,
    max_hours: int | None = Query(None, ge=1, le=100),
    store: play_next_data.StoreName | None = None,
    round_number: int = Query(0, ge=0, le=play_next_data.LAST_ROUND, alias="round"),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    on = upcoming_data.clamp_today(today)
    return play_next_data.play_next(db, profile.id, on, max_hours, store, round_number)


@app.put("/api/v1/play-next/{card_id}/snooze")
def snooze_card(
    card_id: int,
    today: ClientToday = None,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    card = library.owned_or_404(db, BoardCard, card_id, profile, "Card")
    until = play_next_data.snooze(card, upcoming_data.clamp_today(today))
    db.commit()
    return {"card_id": card_id, "snoozed_until": until.isoformat()}


@app.delete("/api/v1/play-next/{card_id}/snooze", status_code=204)
def unsnooze_card(card_id: int, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    library.owned_or_404(db, BoardCard, card_id, profile, "Card").snoozed_until = None
    db.commit()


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
    return progress_data.completion(db, profile)


@app.get("/api/v1/goals")
def get_goals(today: ClientToday = None, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return progress_data.goals(db, profile, upcoming_data.clamp_today(today))


@app.put("/api/v1/goals")
def set_goals(
    payload: GoalsUpdate,
    today: ClientToday = None,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    profile.goal_finished_per_year = payload.goal_finished_per_year
    profile.goal_platinums_per_year = payload.goal_platinums_per_year
    db.commit()
    return progress_data.goals(db, profile, upcoming_data.clamp_today(today))


@app.get("/api/v1/badges")
def get_badges(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return badge_data.badges(db, profile.id)


@app.get("/api/v1/achievements/recent")
def recent_achievements(
    limit: int = Query(50, ge=1, le=achievement_data.MAX_RECENT),
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    return {"unlocks": achievement_data.recent_unlocks(db, profile.id, limit)}


@app.get("/api/v1/integrations")
def get_integrations(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return {**integration_status(db, profile.id), "service": service_status(db, profile)}


@app.put("/api/v1/integrations/steam", dependencies=[Depends(ratelimit.STORE_ACTION)])
def set_steam_id(payload: SteamCredentials, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    if profile.user_id is not None:
        raise HTTPException(409, "Link Steam on the Account page")
    steam_id = (payload.steam_id or "").strip()
    if not steam_id:
        raise HTTPException(400, "Enter a SteamID64")
    saved = credentials_for(db, profile.id, "steam")
    if saved["steam_id"] and saved["steam_id"] != steam_id:
        try:
            persona_name(saved["api_key"], steam_id)
        except SteamError as exc:
            raise HTTPException(502, str(exc)) from exc
    library.lock_library(db, profile.id)
    purge.replace_account(db, profile.id, "steam", credentials_for(db, profile.id, "steam")["steam_id"], steam_id)
    merge_credentials(db, profile.id, "steam", {"steam_id": steam_id})
    return {"configured": bool(get_settings().steam_api_key), "steam_id_hint": "••••" + steam_id[-4:]}


@app.put("/api/v1/integrations/steam/settings")
def set_steam_settings(
    payload: SteamSettings, profile: Profile = Depends(active_profile), db: Session = Depends(get_db)
):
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


def _start_sync(profile: Profile, db: Session, store: Store) -> dict[str, Any]:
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
    return _run_out(library.owned_or_404(db, SyncRun, run_id, profile, "Sync run"))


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


@app.post("/api/v1/sync/{store}/items/{key:path}/match", dependencies=[Depends(ratelimit.IGDB)])
def match_store_item(
    store: str,
    key: str,
    payload: ManualMatch,
    profile: Profile = Depends(active_profile),
    db: Session = Depends(get_db),
):
    store = _store_or_404(store)
    _item_or_404(db, profile, store, key)
    game = library.resolve_game(db, payload)
    db.flush()
    library.lock_library(db, profile.id)
    db.expire_all()
    row = _item_or_404(db, profile, store, key)
    link_item(db, row, game, "manual")

    ensure_card(db, profile.id, game, default_column="owned", explicit=True)
    db.commit()
    return {"matched": True, "game": library.game_summary(game)}


@app.get("/api/v1/stats")
def stats(profile: Profile = Depends(active_profile), db: Session = Depends(get_db)):
    return library.stats(db, profile.id)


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
    return _download(
        export_csv(build_export(db, profile)),
        "text/csv; charset=utf-8",
        filename_for(user and user.display_name, "csv"),
    )


class _MCPEndpoint:
    async def __call__(self, scope, receive, send):
        from .mcp_server import serve

        await serve(scope, receive, send)


app.router.routes.extend(Route(path, _MCPEndpoint()) for path in ("/mcp", "/mcp/"))

frontend_dist = Path(settings.frontend_dist).resolve()
if (frontend_dist / "index.html").exists():

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", ".well-known/")):
            raise HTTPException(404, "Not found")
        candidate = (frontend_dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(frontend_dist):
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            raise HTTPException(404, "Not found")
        return FileResponse(frontend_dist / "index.html", headers={"Cache-Control": "no-cache"})
