"""Nintendo Switch play history through the Nintendo Switch Parental Controls app API (unofficial).

Sign-in is the Nintendo Account session-token flow: the user opens a login link, copies the "Select this
account" link, and pastes it back. The session token (valid about two years) is exchanged for an id token.
This app client needs no f-token from a third-party service. The API only reports playtime per game per
day for a console linked to Parental Controls; it has no owned-library endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .board import ensure_card, link_item
from .igdb import SWITCH_PLATFORM_IDS, IGDBError
from .integrations import (
    credentials_for,
    delete_credentials,
    link_connection,
    nintendo_status,
    profile_user_id,
    save_credentials,
)
from .matching import match_by_title
from .models import NintendoAccount, NintendoLibraryItem, utcnow
from .runs import count_rows, progress_stage, progress_step, run_job, unmatched_games
from .util import https_url

logger = logging.getLogger(__name__)

CLIENT_ID = "54789befb391a838"
REDIRECT_URI = f"npf{CLIENT_ID}://auth"
SCOPES = (
    "openid user moonUser:administration moonDevice:create moonOwnedDevice:administration "
    "moonParentalControlSetting moonParentalControlSetting:update moonParentalControlSettingState "
    "moonPairingState moonSmartDevice:administration moonDailySummary moonMonthlySummary"
)
ACCOUNTS_URL = "https://accounts.nintendo.com/connect/1.0.0"
AUTHORIZE_URL = f"{ACCOUNTS_URL}/authorize"
SESSION_TOKEN_URL = f"{ACCOUNTS_URL}/api/session_token"
TOKEN_URL = f"{ACCOUNTS_URL}/api/token"
SESSION_GRANT = "urn:ietf:params:oauth:grant-type:jwt-bearer-session-token"
API_URL = "https://app.lp1.znma.srv.nintendo.net"
APP_PACKAGE = "com.nintendo.znma"
APP_VERSION = "2.7.0"
APP_BUILD = "740"
OS_VERSION = "34"
USER_AGENT = f"moon_ANDROID/{APP_VERSION} ({APP_PACKAGE}; build:{APP_BUILD}; ANDROID {OS_VERSION})"
MAX_MONTHS = 12


ACCOUNT_URL = "https://api.accounts.nintendo.com/2.0.0/users/me"
LOGIN_TTL = 15 * 60  # seconds the login link stays usable
ALREADY_LINKED = "This Nintendo account is already connected to another Gamestack account"
REJECTED = "Nintendo rejected the session token; link the account again"
NO_DATA_NOTE = "no play data yet: Nintendo records playtime from the day the console was paired"


class NintendoError(RuntimeError):
    """A message that is safe to show to the user."""


class NintendoLinkConflict(NintendoError):
    """The Nintendo account belongs to another Gamestack account."""


class NintendoAuthError(NintendoError):
    """Nintendo rejected the stored session token itself, as opposed to a transient failure."""


def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=45, **kwargs)
    except httpx.HTTPError as exc:
        raise NintendoError("Could not reach Nintendo") from exc


def _json(response: httpx.Response, what: str) -> Any:
    if response.status_code != 200:
        raise NintendoError(f"{what} returned HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise NintendoError(f"{what} returned invalid JSON") from exc


def _random_text() -> str:
    return secrets.token_urlsafe(36)


def login_request() -> tuple[str, str]:
    """The Nintendo login URL and the PKCE verifier that belongs to it."""
    verifier = _random_text()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "session_token_code",
        "scope": SCOPES,
        "session_token_code_challenge": challenge,
        "session_token_code_challenge_method": "S256",
        "state": _random_text(),
        "theme": "login_form",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}", verifier


def parse_redirect(link: str) -> str:
    """The session_token_code in the pasted `npf...://auth#session_token_code=...` link."""
    parts = urlparse((link or "").strip())
    code = (
        parse_qs(parts.fragment).get("session_token_code") or parse_qs(parts.query).get("session_token_code") or [""]
    )[0]
    if not code:
        raise ValueError("the link has no session_token_code; copy the link of the 'Select this account' button")
    return code


def exchange_session_token(code: str, verifier: str) -> str:
    body = _json(
        _request(
            "POST",
            SESSION_TOKEN_URL,
            data={"client_id": CLIENT_ID, "session_token_code": code, "session_token_code_verifier": verifier},
            headers={"User-Agent": USER_AGENT},
        ),
        "Nintendo session token exchange",
    )
    token = body.get("session_token") if isinstance(body, dict) else None
    if not token:
        raise NintendoError("Nintendo returned no session token")
    return str(token)


def fetch_tokens(session_token: str) -> dict[str, Any]:
    response = _request(
        "POST",
        TOKEN_URL,
        json={"client_id": CLIENT_ID, "grant_type": SESSION_GRANT, "session_token": session_token},
        headers={"User-Agent": USER_AGENT},
    )
    if response.status_code in (400, 401):
        raise NintendoAuthError(REJECTED)
    body = _json(response, "Nintendo token request")
    if not isinstance(body, dict) or not body.get("id_token"):
        raise NintendoError("Nintendo returned no id token")
    return body


def fetch_id_token(session_token: str) -> str:
    return str(fetch_tokens(session_token)["id_token"])


def api_get(id_token: str, path: str, **params: Any) -> Any:
    headers = {
        "User-Agent": USER_AGENT,
        "X-Moon-App-Id": APP_PACKAGE,
        "X-Moon-Os": "ANDROID",
        "X-Moon-Os-Version": OS_VERSION,
        "X-Moon-Model": "Pixel 4 XL",
        "X-Moon-App-Display-Version": APP_VERSION,
        "X-Moon-App-Internal-Version": APP_BUILD,
        "X-Moon-TimeZone": "Etc/UTC",
        "X-Moon-Os-Language": "en-US",
        "X-Moon-App-Language": "en-US",
        "Authorization": f"Bearer {id_token}",
    }
    return _json(
        _request("GET", f"{API_URL}{path}", params=params, headers=headers), f"Nintendo {path.rsplit('/', 1)[-1]}"
    )


NO_CONSOLE = "no Switch is linked to this account in the Nintendo Switch Parental Controls app; pair one there first"


def fetch_device_ids(id_token: str) -> list[str]:
    try:
        body = api_get(id_token, "/v2/actions/user/fetchOwnedDevices")
    except NintendoError as exc:
        if "HTTP 404" in str(exc):
            raise NintendoError(NO_CONSOLE) from exc
        raise
    return [str(d["deviceId"]) for d in (body.get("ownedDevices") or []) if isinstance(d, dict) and d.get("deviceId")]


def fetch_daily_summaries(id_token: str, device_id: str) -> list[dict[str, Any]]:
    body = api_get(id_token, "/v2/actions/playSummary/fetchDailySummaries", deviceId=device_id)
    return body.get("dailySummaries") or []


def fetch_monthly_summaries(id_token: str, device_id: str) -> list[dict[str, Any]]:
    """Every available monthly summary (newest first, at most MAX_MONTHS); each is the `summary` object."""
    listing = api_get(id_token, "/v2/actions/playSummary/fetchLatestMonthlySummary", deviceId=device_id)
    months = (listing.get("available") or [])[:MAX_MONTHS]
    out = []
    for month in months:
        body = api_get(
            id_token,
            "/v2/actions/playSummary/fetchMonthlySummary",
            deviceId=device_id,
            year=month["year"],
            month=f"{int(month['month']):02d}",
            containLatest="false",
        )
        out.append(body.get("summary") or {})
    return out


def fetch_known_apps(id_token: str, device_id: str) -> list[dict[str, Any]]:
    """Apps the console reported to Parental Controls (the allow list): title, applicationId, imageUri."""
    body = api_get(id_token, "/v2/actions/parentalControlSetting/fetchParentalControlSetting", deviceId=device_id)
    return body.get("whitelistedApplicationList") or []


def daily_minutes(
    daily: list[dict[str, Any]], monthly: list[dict[str, Any]]
) -> tuple[dict[tuple[str, str], int], dict[str, str]]:
    """Minutes per (day, application id) summed over players, and the titles seen. Daily summaries win over monthly."""
    minutes: dict[tuple[str, str], int] = {}
    for summary in monthly:
        for day in (summary.get("overall") or {}).get("dailyStats") or []:
            for app_id, game in (day.get("games") or {}).items():
                minutes[(day["date"], app_id)] = int(game.get("totalTime") or 0)
    titles: dict[str, str] = {}
    daily_totals: dict[tuple[str, str], int] = defaultdict(int)
    for day in daily:
        for player in day.get("players") or []:
            for played in player.get("playedGames") or []:
                meta = played.get("meta") or {}
                if not meta.get("applicationId"):
                    continue
                daily_totals[(day["date"], meta["applicationId"])] += int(played.get("playingTime") or 0)
                if meta.get("title"):
                    titles[meta["applicationId"]] = meta["title"]
    replaced_days = {d["date"] for d in daily}
    minutes = {k: v for k, v in minutes.items() if k[0] not in replaced_days}
    minutes.update(daily_totals)
    return minutes, titles


def played_titles(minutes: dict[tuple[str, str], int], titles: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Per application id: title, total minutes, first and last day with playtime, number of days played."""
    games: dict[str, dict[str, Any]] = {}
    for (day, app_id), spent in minutes.items():
        if spent <= 0:
            continue
        game = games.setdefault(
            app_id, {"title": titles.get(app_id), "minutes": 0, "days": 0, "first": day, "last": day}
        )
        game["minutes"] += spent
        game["days"] += 1
        game["first"], game["last"] = min(game["first"], day), max(game["last"], day)
    return games


# ---------------------------------------------------------------------------------------------------
# connecting
#
# The login link carries a PKCE challenge, so the matching verifier must still be known when the user pastes
# the "Select this account" link. It is kept in memory, one per profile, for LOGIN_TTL seconds, and is used once.
# This is a single-process app, like the Discord and Steam sign-in states.

_pending_logins: dict[int, tuple[str, float]] = {}
_pending_lock = threading.Lock()


def start_login(profile_id: int) -> str:
    url, verifier = login_request()
    with _pending_lock:
        _pending_logins[profile_id] = (verifier, time.monotonic() + LOGIN_TTL)
    return url


def _take_verifier(profile_id: int) -> str:
    with _pending_lock:
        verifier, expires = _pending_logins.pop(profile_id, ("", 0.0))
    if not verifier or expires < time.monotonic():
        raise NintendoError("The login link expired. Open a new login link and sign in again.")
    return verifier


def _id_token_claims(id_token: str) -> dict[str, Any]:
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}
    return claims if isinstance(claims, dict) else {}


def _fetch_account(access_token: str | None) -> dict[str, Any]:
    """Best effort: the nickname is only shown, so any failure just means no name."""
    if not access_token:
        return {}
    try:
        response = _request("GET", ACCOUNT_URL, headers={"Authorization": f"Bearer {access_token}"})
        body = response.json() if response.status_code == 200 else {}
    except (NintendoError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def link_account(db: Session, user_id: int, account_id: str, nickname: str | None) -> None:
    """Point the user's single Nintendo link at this account (no commit). An account of another user is refused."""
    link_connection(
        db,
        NintendoAccount,
        "nintendo_account_id",
        user_id,
        account_id,
        {"nickname": nickname or ""},
        NintendoLinkConflict(ALREADY_LINKED),
    )


def connect(db: Session, profile_id: int, link: str) -> dict[str, Any]:
    """Turn the pasted "Select this account" link into a stored session token (encrypted), and record which Nintendo
    account it is for the profile's user. Without a user (GAMESTACK_AUTH=none) there is nothing to link."""
    code = parse_redirect(link)
    session_token = exchange_session_token(code, _take_verifier(profile_id))
    tokens = fetch_tokens(session_token)
    profile = _fetch_account(tokens.get("access_token"))
    account_id = str(_id_token_claims(str(tokens["id_token"])).get("sub") or profile.get("id") or "")
    nickname = str(profile["nickname"]) if profile.get("nickname") else None
    user_id = profile_user_id(db, profile_id)
    try:
        if user_id is not None:
            if not account_id:
                raise NintendoError("Could not read your Nintendo account. Try again in a moment.")
            link_account(db, user_id, account_id, nickname)
        save_credentials(
            db, profile_id, "nintendo", {"session_token": session_token, "nickname": nickname}, commit=False
        )
        db.commit()
    except IntegrityError as exc:  # another account linked the same Nintendo account in between
        db.rollback()
        raise NintendoLinkConflict(ALREADY_LINKED) from exc
    except Exception:
        db.rollback()
        raise
    return {"configured": True, "nickname": nickname}


def disconnect(db: Session, profile_id: int) -> None:
    """Forget the stored session token and the account link together."""
    user_id = profile_user_id(db, profile_id)
    if user_id is not None:
        db.execute(delete(NintendoAccount).where(NintendoAccount.user_id == user_id))
    delete_credentials(db, profile_id, "nintendo", commit=False)
    db.commit()


def _id_token(db: Session, profile_id: int) -> str:
    """A fresh id token from the stored session token. A rejected session token is remembered, so the UI asks to
    reconnect and the automatic sync stops trying."""
    creds = credentials_for(db, profile_id, "nintendo")
    if not nintendo_status(creds)["configured"]:
        raise NintendoError("Connect Nintendo first")
    try:
        return fetch_id_token(creds["session_token"])
    except NintendoAuthError:
        save_credentials(db, profile_id, "nintendo", {**creds, "needs_reconnect": True})
        raise


# ---------------------------------------------------------------------------------------------------
# library
#
# Parental Controls reports minutes per game per day for about the last 12 months and has no owned-library
# endpoint, so a title exists once it has been played. Each title keeps its minutes per day (raw_data["days"]).
# A sync merges the days it can see into the stored days, taking the larger value for a day, and sums them. The
# same day seen twice (overlapping syncs, a day in both the daily and the monthly list) is never counted twice,
# and a day that has dropped out of Nintendo's window is kept, so a total never shrinks.

DAY_FORMAT = "%Y-%m-%d"


def _day_start(day: str) -> datetime:
    return datetime.strptime(day, DAY_FORMAT).replace(tzinfo=timezone.utc)


def _read_history(
    id_token: str, skipped: list[dict[str, str]]
) -> tuple[dict[tuple[str, str], int], dict[str, str], dict[str, str]]:
    """Minutes per (day, title id) over all consoles, the names, and the image links (title id -> link)."""
    minutes: dict[tuple[str, str], int] = defaultdict(int)
    names: dict[str, str] = {}
    images: dict[str, str] = {}
    errors: list[NintendoError] = []
    attempts = 0

    def optional(source: str, fetch):
        nonlocal attempts
        attempts += 1
        try:
            return fetch()
        except NintendoError as exc:
            errors.append(exc)
            skipped.append({"source": source, "error": str(exc)})
            logger.warning("Nintendo %s skipped: %s", source, exc)
            return []

    for device_id in fetch_device_ids(id_token):
        daily = optional("daily summaries", lambda: fetch_daily_summaries(id_token, device_id))
        monthly = optional("monthly summaries", lambda: fetch_monthly_summaries(id_token, device_id))
        known = optional("known titles", lambda: fetch_known_apps(id_token, device_id))
        device_minutes, device_names = daily_minutes(daily, monthly)
        for key, spent in device_minutes.items():
            minutes[key] += spent
        for app in known:
            if app.get("applicationId") and app.get("title"):
                names.setdefault(app["applicationId"], app["title"])
            if app.get("applicationId") and app.get("imageUri"):
                images.setdefault(app["applicationId"], app["imageUri"])
        names.update(device_names)
    if errors and len(errors) == attempts:
        raise errors[0]
    return minutes, names, images


def _store_rows(
    db: Session,
    profile_id: int,
    minutes: dict[tuple[str, str], int],
    names: dict[str, str],
    images: dict[str, str],
) -> None:
    days_by_title: dict[str, dict[str, int]] = defaultdict(dict)
    for (day, title_id), spent in minutes.items():
        if spent > 0:
            days_by_title[title_id][day] = spent
    now = utcnow()
    for title_id, days in days_by_title.items():
        row = db.get(NintendoLibraryItem, (profile_id, title_id))
        if row is None:
            row = NintendoLibraryItem(
                profile_id=profile_id, title_id=title_id, source_title=title_id, first_seen_at=now
            )
            db.add(row)
        if names.get(title_id):
            row.source_title = names[title_id][:500]
        raw = dict(row.raw_data or {})
        stored = raw.get("days") or {}
        merged = {day: max(stored.get(day, 0), days.get(day, 0)) for day in stored.keys() | days.keys()}
        raw["days"] = merged
        raw["image_uri"] = images.get(title_id) or raw.get("image_uri")
        row.raw_data = raw
        row.image_url = https_url(raw["image_uri"]) or row.image_url
        row.playtime_forever = sum(merged.values())
        row.first_played_at = _day_start(min(merged))
        row.last_played_at = _day_start(max(merged))
        row.last_seen_at = now
    db.flush()


def has_name(row: NintendoLibraryItem) -> bool:
    return row.source_title != row.title_id


def _match_rows(db: Session, profile_id: int, rows: list[NintendoLibraryItem], counts: dict[str, int]) -> None:
    pending = [row for row in rows if row.igdb_id is None and row.app_type != "other" and has_name(row)]
    progress_stage("Matching titles", len(pending))
    for number, row in enumerate(pending):
        progress_step(number)
        try:
            game, method = match_by_title(db, profile_id, row.source_title, SWITCH_PLATFORM_IDS)
        except IGDBError:
            counts["igdb_lookup_errors"] += 1
            continue
        if game:
            link_item(db, row, game, method)
            ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
            counts["matched_by_platform_search" if method == "platform_search" else "matched_by_title"] += 1
            db.commit()


def run_sync(db: Session, run_id: int) -> None:
    defaults = dict.fromkeys(
        (
            "nintendo_items",
            "unnamed",
            "already_matched",
            "matched_by_platform_search",
            "matched_by_title",
            "igdb_lookup_errors",
            "unmatched",
        ),
        0,
    )
    run_job(db, run_id, (IGDBError, NintendoError), defaults, lambda *args: _sync(db, *args))


def _sync(db: Session, profile_id: int, counts: dict[str, Any], skipped: list[dict[str, str]]) -> dict[str, Any]:
    progress_stage("Signing in to Nintendo")
    id_token = _id_token(db, profile_id)
    progress_stage("Reading play history")
    _store_rows(db, profile_id, *_read_history(id_token, skipped))
    db.commit()

    rows = db.scalars(select(NintendoLibraryItem).where(NintendoLibraryItem.profile_id == profile_id)).all()
    counts["nintendo_items"] = len(rows)
    counts["unnamed"] = sum(1 for row in rows if not has_name(row))
    counts["already_matched"] = sum(1 for row in rows if row.igdb_id is not None)
    _match_rows(db, profile_id, rows, counts)
    counts["unmatched"] = count_rows(db, NintendoLibraryItem, profile_id, unmatched_games(NintendoLibraryItem))
    return {} if rows else {"note": NO_DATA_NOTE}
