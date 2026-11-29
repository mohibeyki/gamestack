"""Nintendo Switch play history through the Nintendo Switch Parental Controls app API (unofficial).

Sign-in is the Nintendo Account session-token flow: the user opens a login link, copies the "Select this
account" link, and pastes it back. The session token (valid about two years) is exchanged for an id token.
This app client needs no f-token from a third-party service. The API only reports playtime per game per
day for a console linked to Parental Controls; it has no owned-library endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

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


class NintendoError(RuntimeError):
    """A message that is safe to show to the user."""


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


def fetch_id_token(session_token: str) -> str:
    response = _request(
        "POST",
        TOKEN_URL,
        json={"client_id": CLIENT_ID, "grant_type": SESSION_GRANT, "session_token": session_token},
        headers={"User-Agent": USER_AGENT},
    )
    if response.status_code in (400, 401):
        raise NintendoError("Nintendo rejected the session token; link the account again")
    body = _json(response, "Nintendo token request")
    token = body.get("id_token") if isinstance(body, dict) else None
    if not token:
        raise NintendoError("Nintendo returned no id token")
    return str(token)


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
