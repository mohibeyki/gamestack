from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, defer, joinedload

from .auth import current_user
from .board import ensure_card, is_dlc, link_dlc_parent
from .config import get_settings
from .database import SessionLocal, get_db, is_sqlite
from .igdb import IGDBError, add_game_by_id, search_games
from .igdb import test_connection as test_igdb_connection
from .integrations import credentials_for, integration_status, save_credentials
from .models import BoardCard, BoardColumn, GameRelationship, IGDBGame, SteamLibraryItem, SyncRun, User, utcnow
from .schemas import (
    AddIGDBGame,
    CardMove,
    CardUpdate,
    ColumnCreate,
    ColumnReorder,
    ColumnUpdate,
    IGDBCredentials,
    ManualMatch,
    SteamCredentials,
    SteamItemClassification,
)
from .security import CredentialError, validate_key
from .steam import SteamError, run_sync
from .steam import test_connection as test_steam_connection

logger = logging.getLogger("backlogg")
# httpx logs every request URL at INFO, and Steam puts the API key in the query string.
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# A sync that has not finished after this long is assumed to have died with its process.
STALE_SYNC = timedelta(minutes=30)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.multi_user and not settings.trusted_proxy_secret:
        logger.warning(
            "USER_HEADER is set without TRUSTED_PROXY_SECRET: anything that can reach this port directly "
            "can impersonate any user. Only expose it to your proxy (see docs/DEPLOYMENT.md)."
        )
    try:
        validate_key()
    except CredentialError as exc:
        logger.warning("%s. Users will not be able to save or use stored credentials.", exc)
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
    title="Backlogg",
    version="0.2.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.enable_docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if settings.enable_docs else None,
)
origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' https://images.igdb.com data:; style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
}


@app.middleware("http")
async def request_guard(request: Request, call_next):
    # The proxy (not this app) authenticates the browser, typically with a cookie the browser attaches
    # to any request. Refuse state-changing requests that another website's page triggered.
    origin = request.headers.get("origin")
    if request.method not in _SAFE_METHODS and origin and origin not in origins:
        # Behind a proxy the browser's host may arrive as Host or as X-Forwarded-Host. A cross-site page
        # cannot set either header, so matching one of them proves the request is same-origin.
        hosts = {request.headers.get("host", ""), request.headers.get("x-forwarded-host", "").split(",")[0].strip()}
        if urlparse(origin).netloc not in hosts - {""}:
            return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
    response = await call_next(request)
    for key, value in _SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    return response


@app.exception_handler(CredentialError)
async def credential_error(_: Request, exc: CredentialError):
    return JSONResponse({"detail": str(exc)}, status_code=503)


# ---------------------------------------------------------------------------------------------------
# helpers


def _owned_or_404(db: Session, model: type, key: int, user: User, label: str):
    """Fetch a row by id only if it belongs to the user; another user's row looks like it doesn't exist."""
    row = db.get(model, key)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, f"{label} not found")
    return row


def _game_summary(game: IGDBGame) -> dict[str, Any]:
    return {
        "igdb_id": game.igdb_id,
        "name": game.name,
        "slug": game.slug,
        "cover_url": game.cover_url,
        "aggregated_rating": game.aggregated_rating,
        "release_date": game.release_date.isoformat() if game.release_date else None,
    }


def _store_out(item: SteamLibraryItem, *, detailed: bool = False) -> dict[str, Any]:
    out = {
        "platform": "Steam",
        "app_id": item.app_id,
        "title": item.source_title,
        "playtime_forever": item.playtime_forever,
        "last_played_at": item.last_played_at.isoformat() if item.last_played_at else None,
    }
    if detailed:
        out["playtime_2weeks"] = item.playtime_2weeks
    return out


def _card_fields(card: BoardCard) -> dict[str, Any]:
    return {
        "notes": card.notes,
        "user_rating": card.user_rating,
        "finish_date": card.finish_date.isoformat() if card.finish_date else None,
    }


def _reindex(db: Session, user_id: int, column_id: int) -> None:
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.user_id == user_id, BoardCard.column_id == column_id)
        .order_by(BoardCard.position, BoardCard.id)
    ).all()
    for i, card in enumerate(cards, 1):
        card.position = i * 1024


def _run_sync_task(run_id: int) -> None:
    with SessionLocal() as db:
        run_sync(db, run_id)


def _run_out(run: SyncRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "platform": run.platform,
        "status": run.status,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "summary": run.summary or {},
        "error_message": run.error_message,
    }


# ---------------------------------------------------------------------------------------------------
# health / identity (health endpoints are unauthenticated so orchestrator probes work)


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


@app.get("/api/v1/me")
def me(user: User = Depends(current_user)):
    return {"name": user.external_id, "multi_user": get_settings().multi_user}


# ---------------------------------------------------------------------------------------------------
# board


@app.get("/api/v1/board")
def get_board(user: User = Depends(current_user), db: Session = Depends(get_db)):
    columns = db.scalars(
        select(BoardColumn).where(BoardColumn.user_id == user.id).order_by(BoardColumn.position, BoardColumn.id)
    ).all()
    cards = db.scalars(
        select(BoardCard)
        .where(BoardCard.user_id == user.id)
        .options(joinedload(BoardCard.game).options(defer(IGDBGame.raw_data)))
        .order_by(BoardCard.column_id, BoardCard.position, BoardCard.id)
    ).all()
    steam_by_game: dict[int, list[SteamLibraryItem]] = {}
    for item in db.scalars(
        select(SteamLibraryItem).where(SteamLibraryItem.user_id == user.id, SteamLibraryItem.igdb_id.is_not(None))
    ):
        steam_by_game.setdefault(item.igdb_id, []).append(item)
    card_game_ids = {card.igdb_id for card in cards}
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
    cards_by_column: dict[int, list[dict[str, Any]]] = {column.id: [] for column in columns}
    for card in cards:
        game = card.game
        if not game:
            continue
        cards_by_column.setdefault(card.column_id, []).append(
            {
                "id": card.id,
                "igdb_id": game.igdb_id,
                "position": card.position,
                **_card_fields(card),
                "game": _game_summary(game),
                "stores": [_store_out(s) for s in steam_by_game.get(game.igdb_id, [])],
                "dlc": [_game_summary(dlc_games[i]) for i in dlc_by_parent.get(game.igdb_id, []) if i in dlc_games],
            }
        )
    return {
        "columns": [
            {"id": c.id, "name": c.name, "position": c.position, "cards": cards_by_column.get(c.id, [])}
            for c in columns
        ]
    }


@app.post("/api/v1/columns", status_code=201)
def create_column(payload: ColumnCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Column name cannot be empty")
    last = db.scalar(select(func.max(BoardColumn.position)).where(BoardColumn.user_id == user.id)) or 0
    column = BoardColumn(user_id=user.id, name=name, position=last + 1024)
    db.add(column)
    db.commit()
    return {"id": column.id, "name": column.name, "position": column.position}


@app.patch("/api/v1/columns/{column_id}")
def update_column(
    column_id: int, payload: ColumnUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    column = _owned_or_404(db, BoardColumn, column_id, user, "Column")
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Column name cannot be empty")
    column.name = name
    db.commit()
    return {"id": column.id, "name": column.name, "position": column.position}


@app.delete("/api/v1/columns/{column_id}", status_code=204)
def delete_column(column_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    column = _owned_or_404(db, BoardColumn, column_id, user, "Column")
    if (db.scalar(select(func.count(BoardColumn.id)).where(BoardColumn.user_id == user.id)) or 0) < 2:
        raise HTTPException(409, "The board must keep at least one column")
    if db.scalar(select(BoardCard.id).where(BoardCard.column_id == column_id).limit(1)):
        raise HTTPException(409, "Move or remove the column's cards before deleting it")
    db.delete(column)
    db.commit()


@app.put("/api/v1/columns/order")
def reorder_columns(payload: ColumnReorder, user: User = Depends(current_user), db: Session = Depends(get_db)):
    columns = db.scalars(select(BoardColumn).where(BoardColumn.user_id == user.id).order_by(BoardColumn.position)).all()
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
def move_card(card_id: int, payload: CardMove, user: User = Depends(current_user), db: Session = Depends(get_db)):
    card = _owned_or_404(db, BoardCard, card_id, user, "Card")
    target = _owned_or_404(db, BoardColumn, payload.target_column_id, user, "Target column")
    origin_id = card.column_id
    target_cards = [
        item
        for item in db.scalars(
            select(BoardCard)
            .where(BoardCard.user_id == user.id, BoardCard.column_id == target.id)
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
        _reindex(db, user.id, origin_id)
    db.commit()
    return {"ok": True, "card_id": card.id, "column_id": card.column_id, "position": card.position}


@app.patch("/api/v1/cards/{card_id}")
def update_card(card_id: int, payload: CardUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    card = _owned_or_404(db, BoardCard, card_id, user, "Card")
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
    q: str = Query(min_length=1, max_length=200), user: User = Depends(current_user), db: Session = Depends(get_db)
):
    try:
        records = search_games(db, user.id, q.strip())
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
def add_game(payload: AddIGDBGame, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        game = add_game_by_id(db, user.id, payload.igdb_id)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc
    card = ensure_card(db, user.id, game, payload.column_id)
    db.commit()
    return {"game": _game_summary(game), "card_id": card.id if card else None, "is_dlc": is_dlc(game)}


@app.get("/api/v1/games/{igdb_id}")
def get_game_detail(igdb_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    game = db.get(IGDBGame, igdb_id)
    if not game:
        raise HTTPException(404, "IGDB game not found; add it through IGDB search or ID first")
    card = db.scalar(select(BoardCard).where(BoardCard.user_id == user.id, BoardCard.igdb_id == igdb_id))
    sources = db.scalars(
        select(SteamLibraryItem).where(SteamLibraryItem.user_id == user.id, SteamLibraryItem.igdb_id == igdb_id)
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
        "stores": [_store_out(item, detailed=True) for item in sources],
        "dlc": [_game_summary(item) for item in dlc_games],
    }


# ---------------------------------------------------------------------------------------------------
# integrations (credentials are per user; instance-wide ones from the environment are the fallback)


@app.get("/api/v1/integrations")
def get_integrations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    # Presence and masked ids only; a secret is never returned.
    return integration_status(db, user.id)


@app.put("/api/v1/integrations/igdb")
def set_igdb_credentials(payload: IGDBCredentials, user: User = Depends(current_user), db: Session = Depends(get_db)):
    existing = credentials_for(db, user.id, "igdb")
    client_id = (payload.client_id or "").strip() or existing.get("client_id", "")
    client_secret = payload.client_secret or existing.get("client_secret", "")
    if not client_id or not client_secret:
        raise HTTPException(400, "Enter both Twitch Client ID and Client Secret")
    save_credentials(db, user.id, "igdb", {"client_id": client_id, "client_secret": client_secret})
    return {"configured": True}


@app.post("/api/v1/integrations/igdb/test")
def test_igdb(user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        count = test_igdb_connection(db, user.id)
    except IGDBError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"connected": True, "sample_result_count": count}


@app.put("/api/v1/integrations/steam")
def set_steam_credentials(payload: SteamCredentials, user: User = Depends(current_user), db: Session = Depends(get_db)):
    existing = credentials_for(db, user.id, "steam")
    api_key = payload.api_key or existing.get("api_key", "")
    steam_id = (payload.steam_id or "").strip() or existing.get("steam_id", "")
    if not api_key or not steam_id:
        raise HTTPException(400, "Enter a SteamID64 (and a Steam API key, unless this server provides one)")
    if not steam_id.isdigit() or len(steam_id) != 17:
        raise HTTPException(400, "SteamID64 must be a 17-digit number")
    # Store only what the user typed, so a server-provided key is not copied into their row.
    stored = {"steam_id": steam_id}
    if payload.api_key:
        stored["api_key"] = payload.api_key
    elif existing.get("api_key") and existing["api_key"] != get_settings().steam_api_key:
        stored["api_key"] = existing["api_key"]
    save_credentials(db, user.id, "steam", stored)
    return {"configured": True, "steam_id_hint": "••••" + steam_id[-4:]}


@app.post("/api/v1/integrations/steam/test")
def test_steam(user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return test_steam_connection(db, user.id)
    except SteamError as exc:
        raise HTTPException(502, str(exc)) from exc


# ---------------------------------------------------------------------------------------------------
# Steam sync


@app.post("/api/v1/sync/steam", status_code=202)
def start_steam_sync(
    background_tasks: BackgroundTasks, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    active = db.scalars(
        select(SyncRun).where(
            SyncRun.user_id == user.id, SyncRun.platform == "steam", SyncRun.status.in_(["queued", "running"])
        )
    ).all()
    now = utcnow()
    for old in active:
        if now - _aware(old.started_at) > STALE_SYNC:
            old.status, old.finished_at = "failed", now
            old.error_message = "Timed out; the sync process most likely stopped"
    db.commit()
    if any(run.status in ("queued", "running") for run in active):
        raise HTTPException(409, "A Steam sync is already in progress")
    if not integration_status(db, user.id)["steam"]["configured"]:
        raise HTTPException(409, "Configure Steam in the Sync tab before syncing")
    run = SyncRun(user_id=user.id, platform="steam", status="queued", summary={})
    db.add(run)
    db.commit()
    # Two simultaneous requests can both pass the check above; the one with the higher id backs off.
    earlier = db.scalar(
        select(SyncRun.id).where(
            SyncRun.user_id == user.id,
            SyncRun.platform == "steam",
            SyncRun.status.in_(["queued", "running"]),
            SyncRun.id < run.id,
        )
    )
    if earlier:
        db.delete(run)
        db.commit()
        raise HTTPException(409, "A Steam sync is already in progress")
    background_tasks.add_task(_run_sync_task, run.id)
    return {"id": run.id, "status": run.status}


@app.get("/api/v1/sync/runs")
def list_sync_runs(
    limit: int = Query(default=20, ge=1, le=100), user: User = Depends(current_user), db: Session = Depends(get_db)
):
    runs = db.scalars(select(SyncRun).where(SyncRun.user_id == user.id).order_by(SyncRun.id.desc()).limit(limit)).all()
    return {"runs": [_run_out(run) for run in runs]}


@app.get("/api/v1/sync/runs/{run_id}")
def get_sync_run(run_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _run_out(_owned_or_404(db, SyncRun, run_id, user, "Sync run"))


@app.get("/api/v1/sync/steam/items")
def steam_items(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(SteamLibraryItem).where(SteamLibraryItem.user_id == user.id).order_by(SteamLibraryItem.source_title)
    ).all()
    return {
        "items": [
            {
                "app_id": row.app_id,
                "title": row.source_title,
                "app_type": row.app_type,
                "igdb_id": row.igdb_id,
                "playtime_forever": row.playtime_forever,
                "last_played_at": row.last_played_at.isoformat() if row.last_played_at else None,
            }
            for row in rows
        ]
    }


@app.get("/api/v1/sync/steam/unmatched")
def unmatched_steam(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.scalars(
        select(SteamLibraryItem)
        .where(
            SteamLibraryItem.user_id == user.id,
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
    app_id: str, payload: SteamItemClassification, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    row = db.get(SteamLibraryItem, (user.id, app_id))
    if not row:
        raise HTTPException(404, "Steam library item not found")
    row.app_type = payload.app_type
    db.commit()
    return {"app_id": row.app_id, "app_type": row.app_type}


@app.post("/api/v1/sync/steam/items/{app_id}/match")
def match_steam_item(
    app_id: str, payload: ManualMatch, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    row = db.get(SteamLibraryItem, (user.id, app_id))
    if not row:
        raise HTTPException(404, "Steam library item not found")
    try:
        game = add_game_by_id(db, user.id, payload.igdb_id)
    except IGDBError as exc:
        raise HTTPException(404 if "No IGDB game" in str(exc) else 502, str(exc)) from exc
    row.igdb_id = game.igdb_id
    row.match_method = "manual"
    row.app_type = "dlc" if is_dlc(game) else "game"
    # Steam-owned games default to Owned; an existing card keeps its placement. DLC nests under its base game.
    ensure_card(db, user.id, game, default_column="owned")
    link_dlc_parent(db, game)
    db.commit()
    return {"matched": True, "game": _game_summary(game)}


@app.get("/api/v1/stats")
def stats(user: User = Depends(current_user), db: Session = Depends(get_db)):
    counts = dict(
        db.execute(
            select(BoardCard.column_id, func.count(BoardCard.id))
            .where(BoardCard.user_id == user.id)
            .group_by(BoardCard.column_id)
        ).all()
    )
    columns = db.scalars(select(BoardColumn).where(BoardColumn.user_id == user.id).order_by(BoardColumn.position)).all()
    return {
        "game_count": sum(counts.values()),
        "column_counts": [{"id": c.id, "name": c.name, "count": counts.get(c.id, 0)} for c in columns],
    }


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
