from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from . import ephemeral
from .config import get_settings
from .models import GameRelationship, IGDBGame, IGDBQueryCache, utcnow
from .util import clip, from_timestamp, https_url

logger = logging.getLogger(__name__)


class IGDBError(RuntimeError):
    pass


TOKEN_SAFETY_SECONDS = 60
_token_cache: dict[str, tuple[str, float]] = {}
_token_lock = threading.Lock()
# IGDB allows 4 requests/second per client; all users of an instance may share one client.
_MIN_INTERVAL = 0.27
_throttle_lock = threading.Lock()
_last_call = 0.0


def _throttle() -> None:
    global _last_call
    with _throttle_lock:
        wait = _MIN_INTERVAL - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


GAME_FIELDS = (
    "*,cover.*,genres.*,platforms.*,release_dates.*,involved_companies.company.*,"
    "parent_game,dlcs,expansions,standalone_expansions"
)


def is_configured() -> bool:
    settings = get_settings()
    return bool(settings.igdb_client_id and settings.igdb_client_secret)


def _token_key(client_id: str) -> str:
    return ephemeral.key_for("igdb_token", client_id)


def _cached_token(client_id: str) -> str | None:
    """The service-wide Twitch app token while it is still good: this process first, then the shared table."""
    with _token_lock:
        cached = _token_cache.get(client_id)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    shared = ephemeral.peek(_token_key(client_id))
    if shared is None:
        return None
    token, seconds_left = shared
    with _token_lock:
        _token_cache[client_id] = (token, time.monotonic() + seconds_left)
    return token


def _remember_token(client_id: str, token: str, lifetime_seconds: int) -> None:
    usable_seconds = max(1, lifetime_seconds - TOKEN_SAFETY_SECONDS)
    with _token_lock:
        _token_cache[client_id] = (token, time.monotonic() + usable_seconds)
    ephemeral.put(_token_key(client_id), token, usable_seconds)


def _forget_token(client_id: str) -> None:
    with _token_lock:
        _token_cache.pop(client_id, None)
    ephemeral.delete_prefix(_token_key(client_id))


def _token() -> tuple[str, str]:
    settings = get_settings()
    client_id, secret = settings.igdb_client_id, settings.igdb_client_secret
    if not client_id or not secret:
        raise IGDBError("IGDB is not configured on this server")
    cached = _cached_token(client_id)
    if cached:
        return client_id, cached
    try:
        response = httpx.post(
            settings.twitch_token_url,
            data={
                "client_id": client_id,
                "client_secret": secret,
                "grant_type": "client_credentials",
            },
            timeout=20,
        )
    except httpx.HTTPError as exc:
        raise IGDBError("Could not reach Twitch authentication service") from exc
    if response.status_code != 200:
        raise IGDBError(f"Twitch authentication failed (HTTP {response.status_code})")
    try:
        body = response.json()
    except ValueError as exc:
        raise IGDBError("Twitch authentication returned invalid JSON") from exc
    token = body.get("access_token")
    if not token:
        raise IGDBError("Twitch authentication response did not include a token")
    _remember_token(client_id, token, int(body.get("expires_in", 3600)))
    return client_id, token


def _request(
    db: Session, query: str, endpoint: str = "games", ttl_hours: float | None = None, stale_ok: bool = False
) -> list[dict[str, Any]]:
    """The answer to a query: from the cache while it is younger than `ttl_hours`, or, with `stale_ok`, whatever the
    cache holds however old (the scheduled refresh keeps it fresh). `ttl_hours=0` always asks IGDB."""
    settings = get_settings()
    max_age_seconds = (settings.igdb_cache_ttl_hours if ttl_hours is None else ttl_hours) * 3600
    key = hashlib.sha256(f"{endpoint}\0{query}".encode()).hexdigest()
    cached = db.get(IGDBQueryCache, key)
    if cached:
        age = (utcnow() - cached.fetched_at.replace(tzinfo=timezone.utc)).total_seconds()
        if stale_ok or age < max_age_seconds:
            return cached.raw_data
    client_id, token = _token()
    last_status = None
    token_renewed = False
    for attempt in range(4):
        _throttle()
        try:
            response = httpx.post(
                f"{settings.igdb_base_url}/{endpoint}",
                content=query,
                headers={"Client-ID": client_id, "Authorization": f"Bearer {token}", "Content-Type": "text/plain"},
                timeout=30,
            )
        except httpx.HTTPError as exc:
            if attempt == 3:
                raise IGDBError("IGDB request failed after retries") from exc
            time.sleep(min(2**attempt, 8))
            continue
        last_status = response.status_code
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 3:
                break
            time.sleep(min(2**attempt, 8))
            continue
        if response.status_code == 401 and not token_renewed:
            _forget_token(client_id)
            client_id, token = _token()
            token_renewed = True
            continue
        if response.status_code != 200:
            # Do not include provider response bodies; they can echo sensitive data.
            raise IGDBError(f"IGDB returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise IGDBError("IGDB returned invalid JSON") from exc
        if not isinstance(data, list):
            raise IGDBError("IGDB returned an unexpected response")
        _remember(db, key, query, data)
        return data
    raise IGDBError(f"IGDB request failed after retries (HTTP {last_status})")


def _remember(db: Session, key: str, query: str, data: list[dict[str, Any]]) -> None:
    """Cache an answer in a short session of its own, so the caller's session is never committed or rolled back.
    Expired answers are removed on the way. The cache is only a shortcut: a failed write is ignored."""
    now = utcnow()
    try:
        with Session(db.get_bind()) as cache:
            cache.execute(
                delete(IGDBQueryCache).where(
                    IGDBQueryCache.fetched_at < now - timedelta(hours=get_settings().igdb_cache_ttl_hours)
                )
            )
            row = cache.get(IGDBQueryCache, key)
            if row is None:
                cache.add(IGDBQueryCache(cache_key=key, query_text=query, raw_data=data, fetched_at=now))
            else:
                row.query_text, row.raw_data, row.fetched_at = query, data, now
            cache.commit()
    except SQLAlchemyError:
        logger.info("IGDB answer was not cached (another request may have cached it first)")


# IGDB platform ids for PlayStation consoles.
PLATFORM_IDS = {"PS3": 9, "Vita": 46, "PS4": 48, "PS5": 167}
XBOX_PLATFORM_IDS = {"Xbox360": 12, "XboxOne": 49, "XboxSeries": 169, "PC": 6}  # titlehub device name -> IGDB id
SWITCH_PLATFORM_IDS = [130, 508]  # Nintendo Switch, Nintendo Switch 2


def search_games(
    db: Session,
    title: str,
    limit: int = 12,
    *,
    platforms: list[int] | None = None,
    with_alternative_names: bool = False,
) -> list[dict[str, Any]]:
    escaped = title.replace("\\", "\\\\").replace('"', '\\"').strip()
    if not escaped:
        return []
    fields = GAME_FIELDS + (",alternative_names.name" if with_alternative_names else "")
    where = f" where platforms = ({','.join(str(int(p)) for p in sorted(set(platforms)))});" if platforms else ""
    query = f'search "{escaped}"; fields {fields};{where} limit {max(1, min(limit, 25))};'
    return _request(db, query)


GAME_BATCH_SIZE = 200


def _fetch_games(
    db: Session, ids: list[int], ttl_hours: float | None = None, stale_ok: bool = False
) -> list[dict[str, Any]]:
    """The full IGDB records of these games, asked for in batches that stay within IGDB's query limits."""
    ids = sorted(set(int(x) for x in ids if int(x) > 0))
    result: list[dict[str, Any]] = []
    for start in range(0, len(ids), GAME_BATCH_SIZE):
        batch = ids[start : start + GAME_BATCH_SIZE]
        query = f"fields {GAME_FIELDS}; where id = ({','.join(map(str, batch))}); limit 500;"
        result.extend(_request(db, query, ttl_hours=ttl_hours, stale_ok=stale_ok))
    return result


def get_games_by_ids(db: Session, ids: list[int]) -> list[dict[str, Any]]:
    result = _fetch_games(db, ids)
    if not result:
        return []
    # Fetch related DLC/expansions in batches so their IGDB payloads and hierarchy
    # are available locally too. Do not repeatedly fetch records already stored.
    present = {int(item["id"]) for item in result if item.get("id")}
    related_ids: set[int] = set()
    for item in result:
        for field in ("dlcs", "expansions", "standalone_expansions", "parent_game"):
            values = item.get(field) or []
            if not isinstance(values, list):
                values = [values]
            for value in values:
                if isinstance(value, dict):
                    value = value.get("id")
                if value:
                    related_ids.add(int(value))
    already_stored = (
        set(db.scalars(select(IGDBGame.igdb_id).where(IGDBGame.igdb_id.in_(related_ids))).all())
        if related_ids
        else set()
    )
    result.extend(_fetch_games(db, sorted(related_ids - present - already_stored)))
    return result


# ---------------------------------------------------------------------------------------------------
# upcoming releases

UPCOMING_TTL_HOURS = 6
MAIN_GAME_TYPES = (0, 8, 9)  # IGDB game_type: main game, remake, remaster (no DLC, bundles, ports, mods)
DATED_HYPES_MIN = 10  # IGDB "hypes": people who pressed Hyped. Below this a dated game is mostly shovelware
UNDATED_HYPES_MIN = 25  # a game without a date must be clearly anticipated to be worth listing as TBA
UNLISTED_GAME_STATUSES = (6, 7)  # IGDB game_status ids: cancelled, rumored. A game without a status is listed
TBD_FORMAT = 7
IMPRECISE_FORMATS = (1, 2, 3, 4, 5, 6)  # month, year, Q1-Q4: IGDB dates these at the end of the period
RELEASES_PAGE_SIZE = 500
RELEASES_MAX_PAGES = 4
IMPRECISE_LOOKBACK_DAYS = 365
UNDATED_LIMIT = 100


def _day_start(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def _is_anticipated(game: dict[str, Any], hypes_min: int) -> bool:
    status = game.get("game_status")
    status_id = status.get("id") if isinstance(status, dict) else status
    return (
        bool(game.get("id"))
        and (game.get("hypes") or 0) >= hypes_min
        and game.get("game_type") in MAIN_GAME_TYPES
        and bool(game.get("cover"))
        and status_id not in UNLISTED_GAME_STATUSES
    )


def _releases_in_window(db: Session, where: str, ttl_hours: float, stale_ok: bool) -> list[int]:
    """The ids of the games of the release dates matching `where`, oldest date first, read page by page up to a cap."""
    game_ids: dict[int, None] = {}
    for page in range(RELEASES_MAX_PAGES):
        query = (
            f"fields game,date,date_format,platform; where {where};"
            f" sort date asc; limit {RELEASES_PAGE_SIZE}; offset {page * RELEASES_PAGE_SIZE};"
        )
        rows = _request(db, query, endpoint="release_dates", ttl_hours=ttl_hours, stale_ok=stale_ok)
        game_ids.update((int(row["game"]), None) for row in rows if isinstance(row.get("game"), int))
        if len(rows) < RELEASES_PAGE_SIZE:
            break
    else:
        logger.warning(
            "Upcoming: release dates were cut at %s rows; later games are missing",
            RELEASES_MAX_PAGES * RELEASES_PAGE_SIZE,
        )
    return list(game_ids)


def upcoming_candidates(
    db: Session, since: date, until: date, platform_ids: list[int], refresh: bool = False
) -> list[dict[str, Any]]:
    """Anticipated main games on these platforms, from three queries that IGDB answers and the cache keeps for
    UPCOMING_TTL_HOURS: games with a release date entry on these platforms between `since` and `until` (not TBD),
    games whose month, quarter or year ended in the year before `since` (so they can show as TBA), and games without
    a date. `since` is rounded down to the week so the query text, and with it the cache row, stays the same
    for days; callers filter the exact window themselves. An answer past its age is still served (nobody waits on
    IGDB when anything is cached); with `refresh` every answer is asked again (the scheduled refresh)."""
    ttl_hours = 0 if refresh else UPCOMING_TTL_HOURS
    stale_ok = not refresh
    since = since - timedelta(days=since.weekday())
    platforms = f"platform = ({','.join(map(str, sorted(platform_ids)))})"
    game_filter = f"game.hypes >= {DATED_HYPES_MIN} & game.game_type = ({','.join(map(str, MAIN_GAME_TYPES))})"
    window = f"date >= {_day_start(since)} & date < {_day_start(until + timedelta(days=1))}"
    lookback = f"date >= {_day_start(since - timedelta(days=IMPRECISE_LOOKBACK_DAYS))} & date < {_day_start(since)}"
    dated_ids = _releases_in_window(
        db,
        f"{window} & {platforms} & date_format != {TBD_FORMAT} & {game_filter}",
        ttl_hours,
        stale_ok,
    ) + _releases_in_window(
        db,
        f"{lookback} & {platforms} & date_format = ({','.join(map(str, IMPRECISE_FORMATS))}) & {game_filter}",
        ttl_hours,
        stale_ok,
    )
    games = _fetch_games(db, dated_ids, ttl_hours=0 if refresh else None, stale_ok=stale_ok)
    undated_query = (
        f"fields {GAME_FIELDS}; where game_type = ({','.join(map(str, MAIN_GAME_TYPES))}) & cover != null"
        f" & platforms = ({','.join(map(str, sorted(platform_ids)))}) & hypes >= {UNDATED_HYPES_MIN}"
        f" & first_release_date = null; sort hypes desc; limit {UNDATED_LIMIT};"
    )
    undated = _request(db, undated_query, ttl_hours=ttl_hours, stale_ok=stale_ok)
    wanted = [game for game in games if _is_anticipated(game, DATED_HYPES_MIN)]
    wanted += [game for game in undated if _is_anticipated(game, UNDATED_HYPES_MIN)]
    return list({game["id"]: game for game in wanted}.values())


# IGDB external_game_source ids.
EXTERNAL_STEAM = 1
EXTERNAL_GOG = 5
EXTERNAL_PLAYSTATION_STORE_US = 36


def external_game_map(db: Session, uids: list[str], source: int) -> dict[str, int]:
    """Store ids (uids) that IGDB maps to exactly one game, for one external source."""
    candidates: dict[str, set[int]] = {}
    # Group conditions into batches to avoid one IGDB request per title.
    for start in range(0, len(uids), 40):
        batch = uids[start : start + 40]
        escaped = ",".join('"' + uid.replace("\\", "").replace('"', "") + '"' for uid in batch)
        query = (
            f"fields uid,game,external_game_source; where uid = ({escaped}) & external_game_source = {int(source)};"
            " limit 500;"
        )
        for external in _request(db, query, endpoint="external_games"):
            uid, game = external.get("uid"), external.get("game")
            if uid is not None and game:
                candidates.setdefault(str(uid), set()).add(int(game))
    # If IGDB has multiple mappings for a store id, force manual resolution.
    return {uid: next(iter(ids)) for uid, ids in candidates.items() if len(ids) == 1}


def games_for_store_ids(db: Session, uids: list[str], source: int) -> dict[str, IGDBGame]:
    """The IGDB games that IGDB maps one-to-one to these store ids (one external source), saved to the catalog.

    One lookup of the ids and one fetch of the games, however many ids there are. Raises IGDBError."""
    mapping = external_game_map(db, uids, source) if uids else {}
    ids = sorted(set(mapping.values()))
    records = get_games_by_ids(db, ids) if ids else []
    saved = {game.igdb_id: game for game in upsert_igdb_games(db, records)} if records else {}
    if saved:
        refresh_time_to_beat(db, list(saved))
    return {uid: saved[igdb_id] for uid, igdb_id in mapping.items() if igdb_id in saved}


def upsert_igdb_games(db: Session, records: list[dict[str, Any]]) -> list[IGDBGame]:
    """Save IGDB records into the shared catalog, tolerating another user inserting the same game at once."""
    try:
        return _upsert_igdb_games(db, records)
    except IntegrityError:
        db.rollback()  # the rows we lost the race for now exist, so a second pass updates instead of inserting
        return _upsert_igdb_games(db, records)


def _upsert_igdb_games(db: Session, records: list[dict[str, Any]]) -> list[IGDBGame]:
    saved: list[IGDBGame] = []
    by_id: dict[int, IGDBGame] = {}
    for record in records:
        if not record.get("id") or not record.get("name"):
            continue
        igdb_id = int(record["id"])
        cover = record.get("cover") or {}
        cover_url = https_url(cover.get("url") if isinstance(cover, dict) else None)
        release_dates = record.get("release_dates") or []
        release_date = None
        if isinstance(release_dates, list):
            stamps = [from_timestamp(x.get("date")) for x in release_dates if isinstance(x, dict)]
            release_date = min((x.date() for x in stamps if x), default=None)
        game = db.get(IGDBGame, igdb_id)
        if game is None:
            game = IGDBGame(igdb_id=igdb_id, name=record["name"])
            db.add(game)
        game.name = str(record["name"])[:500]
        game.slug = clip(record.get("slug"), 500)
        game.cover_url = cover_url
        game.aggregated_rating = record.get("aggregated_rating")
        game.release_date = release_date
        game.raw_data = record
        game.fetched_at = utcnow()
        by_id[igdb_id] = game
        saved.append(game)
    db.flush()

    # Persist known parent/child relationships in the shared IGDB catalog. Only look at the ids that
    # these records mention, so the cost does not grow with the size of the whole catalog.
    def _ref(value: Any) -> int | None:
        if isinstance(value, dict):
            value = value.get("id")
        try:
            return int(value) if value else None
        except (TypeError, ValueError):
            return None

    record_ids = {int(r["id"]) for r in records if r.get("id")}
    mentioned = set(record_ids)
    for record in records:
        for field in ("dlcs", "expansions", "standalone_expansions"):
            values = record.get(field) or []
            mentioned.update(x for x in map(_ref, values if isinstance(values, list) else [values]) if x)
        parent = _ref(record.get("parent_game"))
        if parent:
            mentioned.add(parent)
    known_ids = set(db.scalars(select(IGDBGame.igdb_id).where(IGDBGame.igdb_id.in_(mentioned))).all())
    relationship_keys = {
        (r.parent_igdb_id, r.child_igdb_id, r.kind)
        for r in db.scalars(
            select(GameRelationship).where(
                GameRelationship.parent_igdb_id.in_(mentioned) | GameRelationship.child_igdb_id.in_(mentioned)
            )
        ).all()
    }

    def _relate(parent_id: int, child_id: int) -> None:
        relation = (parent_id, child_id, "dlc")
        if parent_id in known_ids and child_id in known_ids and relation not in relationship_keys:
            db.add(GameRelationship(parent_igdb_id=parent_id, child_igdb_id=child_id, kind="dlc"))
            relationship_keys.add(relation)

    for record in records:
        if not record.get("id"):
            continue
        record_id = int(record["id"])
        for field in ("dlcs", "expansions", "standalone_expansions"):
            values = record.get(field) or []
            for child in map(_ref, values if isinstance(values, list) else [values]):
                if child:
                    _relate(record_id, child)
        parent = _ref(record.get("parent_game"))
        if parent:
            _relate(parent, record_id)
    db.commit()
    return saved


def add_game_by_id(db: Session, igdb_id: int) -> IGDBGame:
    existing = db.get(IGDBGame, igdb_id)
    if existing:
        return existing
    records = get_games_by_ids(db, [igdb_id])
    if records:
        upsert_igdb_games(db, records)
    game = db.get(IGDBGame, igdb_id)
    if not game:
        raise IGDBError(f"No IGDB game found with ID {igdb_id}")
    refresh_time_to_beat(db, [igdb_id])
    return game


_IGDB_URL = re.compile(
    r"^(?:https?://)?(?:www\.|m\.)?igdb\.com/games/([a-z0-9][a-z0-9_.-]*)(?:/[^?#]*)?(?:[?#].*)?$", re.IGNORECASE
)
IGDB_REF_HELP = "Enter an IGDB ID or an IGDB game link like https://www.igdb.com/games/hades"


def parse_igdb_ref(text: str) -> int | str:
    """The IGDB id (an int) or the slug (a str) named by an ID or an igdb.com game link."""
    text = text.strip()
    if text.isascii() and text.isdigit() and int(text) > 0:
        return int(text)
    match = _IGDB_URL.match(text)
    if not match:
        raise ValueError(IGDB_REF_HELP)
    return match.group(1).lower()


def add_game_by_slug(db: Session, slug: str) -> IGDBGame:
    """The game with this IGDB link name. IGDB answers first; a stored game is used only when IGDB is unavailable."""
    try:
        records = _request(db, f'fields id; where slug = "{slug}"; limit 1;')
    except IGDBError:
        stored = db.scalar(select(IGDBGame).where(IGDBGame.slug == slug))
        if stored:
            return stored
        raise
    if not records or not records[0].get("id"):
        raise IGDBError(f"No IGDB game found with the link name {slug}")
    return add_game_by_id(db, int(records[0]["id"]))


# ---------------------------------------------------------------------------------------------------
# time to beat (IGDB game_time_to_beats; values are seconds)

TTB_ENDPOINT = "game_time_to_beats"
# A game IGDB has no figure for is asked again rarely; one with a figure is refreshed now and then.
TTB_RECHECK_UNKNOWN = timedelta(days=30)
TTB_RECHECK_KNOWN = timedelta(days=90)


def _seconds(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def fetch_time_to_beat(db: Session, ids: list[int]) -> int:
    """Ask IGDB for the time to beat of stored games (batched by id) and save it. Returns how many have a figure.

    Every asked game gets `ttb_checked_at`, also those IGDB knows nothing about. Raises IGDBError when IGDB cannot
    be reached; nothing is marked as checked then. Ids that are not stored yet are ignored.
    """
    ids = sorted({int(x) for x in ids if int(x) > 0})
    found = 0
    for start in range(0, len(ids), 200):
        batch = ids[start : start + 200]
        query = (
            f"fields game_id,hastily,normally,completely,count; where game_id = ({','.join(map(str, batch))});"
            " limit 500;"
        )
        records = _request(db, query, endpoint=TTB_ENDPOINT)
        by_game: dict[int, dict[str, Any]] = {}
        for record in records:
            try:
                game_id = int(record["game_id"])
            except (KeyError, TypeError, ValueError):
                continue
            # IGDB may hold several rows per game; the one with the most submissions is the most reliable.
            if game_id not in by_game or (record.get("count") or 0) > (by_game[game_id].get("count") or 0):
                by_game[game_id] = record
        now = utcnow()
        for game in db.scalars(select(IGDBGame).where(IGDBGame.igdb_id.in_(batch))):
            record = by_game.get(game.igdb_id)
            game.ttb_checked_at = now
            if record is None:
                continue  # keep an earlier figure rather than erase it
            game.ttb_hastily = _seconds(record.get("hastily"))
            game.ttb_normally = _seconds(record.get("normally"))
            game.ttb_completely = _seconds(record.get("completely"))
            game.ttb_count = _seconds(record.get("count"))
            found += any((game.ttb_hastily, game.ttb_normally, game.ttb_completely))
        db.commit()
    return found


def refresh_time_to_beat(db: Session, ids: list[int]) -> None:
    """fetch_time_to_beat for code that must not fail because of it (syncs, adding a game)."""
    try:
        fetch_time_to_beat(db, ids)
    except Exception:  # IGDBError, or a database hiccup: the lazy backfill will try again later
        db.rollback()


def _ttb_due_clause(now: datetime):
    """Never asked, or no figure and asked before the short recheck, or asked before the long."""
    no_figure = and_(
        *(
            or_(column.is_(None), column == 0)
            for column in (IGDBGame.ttb_hastily, IGDBGame.ttb_normally, IGDBGame.ttb_completely)
        )
    )
    return or_(
        IGDBGame.ttb_checked_at.is_(None),
        and_(no_figure, IGDBGame.ttb_checked_at < now - TTB_RECHECK_UNKNOWN),
        IGDBGame.ttb_checked_at < now - TTB_RECHECK_KNOWN,
    )


def backfill_time_to_beat(db: Session, limit: int = 100) -> int:
    """Look up time to beat for at most `limit` stored games never asked about, or due again.

    Never-asked games come first, then the longest overdue. The due test runs in SQL before the limit, so games that
    are not due can never crowd out ones that are. One IGDB request per 200 games, so a call is cheap and bounded.
    """
    due = db.scalars(
        select(IGDBGame.igdb_id)
        .where(_ttb_due_clause(utcnow()))
        .order_by(IGDBGame.ttb_checked_at.is_not(None), IGDBGame.ttb_checked_at, IGDBGame.igdb_id)
        .limit(limit)
    ).all()
    return fetch_time_to_beat(db, due) if due else 0
