"""Xbox sign-in and library through Xbox Live (the web APIs that xbox-webapi-python and Home Assistant use).

The user signs in at Microsoft with an Azure app that the server owner registered (XBOX_CLIENT_ID and
XBOX_CLIENT_SECRET). The Microsoft access token becomes an Xbox user token and then an XSTS token, which carries
the xuid, the gamertag and the user hash for the `XBL3.0 x={uhs};{token}` header. Microsoft rotates the refresh
token on every refresh, so the newest one is always stored.

Title history (titlehub) lists the titles the account has played, with achievement progress and images. There is no
owned-library endpoint, so a title exists once it has been played. Achievements come from achievements.xboxlive.com
(Xbox One and Series titles, and Xbox 360 titles through the older endpoint) and playtime from the MinutesPlayed
stat of userstats.xboxlive.com.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from .config import get_settings
from .models import utcnow
from .util import parse_time

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://login.live.com/oauth20_authorize.srf"
TOKEN_URL = "https://login.live.com/oauth20_token.srf"
SCOPE = "Xboxlive.signin Xboxlive.offline_access"
USER_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
TITLEHUB_URL = "https://titlehub.xboxlive.com"
ACHIEVEMENTS_URL = "https://achievements.xboxlive.com"
USERSTATS_URL = "https://userstats.xboxlive.com"

DECORATIONS = "achievement,image,scid"
HISTORY_LIMIT = 999
ACHIEVEMENT_PAGE = 200
MAX_ACHIEVEMENT_PAGES = 10
ONE_CONTRACT = "4"
LEGACY_CONTRACT = "3"
LEGACY_DEVICES = {"Xbox360"}

EXPIRED = "Microsoft rejected the stored Xbox sign-in; connect Xbox again"
XSTS_ERRORS = {
    2148916233: "This Microsoft account has no Xbox profile. Create a gamertag at xbox.com, then try again",
    2148916235: "Xbox Live is not available in the country of this Microsoft account",
    2148916236: "This Microsoft account needs Xbox age verification. Finish it at xbox.com, then try again",
    2148916237: "This Microsoft account needs Xbox age verification. Finish it at xbox.com, then try again",
    2148916238: "This is a child account. Add it to a Microsoft family and let an adult allow Xbox Live",
}


class XboxError(RuntimeError):
    """A message that is safe to show to the user."""


class XboxAuthError(XboxError):
    """Microsoft rejected the stored refresh token itself, as opposed to a transient failure."""


class XboxRateLimited(XboxError):
    """Xbox Live answered HTTP 429."""


@dataclass(frozen=True)
class XboxSession:
    xuid: str
    gamertag: str
    user_hash: str
    token: str

    @property
    def authorization(self) -> str:
        return f"XBL3.0 x={self.user_hash};{self.token}"


def is_configured() -> bool:
    settings = get_settings()
    return bool(settings.xbox_client_id and settings.xbox_client_secret)


def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=45, **kwargs)
    except httpx.HTTPError as exc:
        raise XboxError("Could not reach Xbox") from exc


def _json(response: httpx.Response, what: str) -> Any:
    if response.status_code == 429:
        raise XboxRateLimited(f"{what} was rate limited by Xbox Live")
    if response.status_code != 200:
        raise XboxError(f"{what} returned HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise XboxError(f"{what} returned invalid JSON") from exc


# ---------------------------------------------------------------------------------------------------
# sign-in


def login_url(redirect_uri: str, state: str) -> str:
    query = {
        "client_id": get_settings().xbox_client_id,
        "response_type": "code",
        "approval_prompt": "auto",
        "scope": SCOPE,
        "redirect_uri": redirect_uri,
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _token_request(data: dict[str, str]) -> dict[str, Any]:
    settings = get_settings()
    response = _request(
        "POST",
        TOKEN_URL,
        data={**data, "client_id": settings.xbox_client_id, "client_secret": settings.xbox_client_secret},
    )
    if response.status_code in (400, 401):
        try:
            rejected = response.json().get("error") == "invalid_grant"
        except (ValueError, AttributeError):
            rejected = False
        if rejected:
            raise XboxAuthError(EXPIRED)
    body = _json(response, "Microsoft sign-in")
    if not isinstance(body, dict):
        raise XboxError("Microsoft returned an unexpected sign-in response")
    return body


def token_payload(body: dict[str, Any]) -> dict[str, Any]:
    """The values to store from a token answer: the access token with its expiry, and the refresh token."""
    try:
        return {
            "access_token": str(body["access_token"]),
            "access_expires_at": (utcnow() + timedelta(seconds=int(body["expires_in"]))).isoformat(),
            "refresh_token": str(body["refresh_token"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise XboxError("Microsoft returned an unexpected sign-in response") from exc


def exchange_code(code: str, redirect_uri: str) -> dict[str, Any]:
    return token_payload(
        _token_request({"grant_type": "authorization_code", "code": code, "scope": SCOPE, "redirect_uri": redirect_uri})
    )


def refresh_tokens(refresh_token: str) -> dict[str, Any]:
    return token_payload(
        _token_request({"grant_type": "refresh_token", "scope": SCOPE, "refresh_token": refresh_token})
    )


def xbox_session(access_token: str) -> XboxSession:
    """Trade a Microsoft access token for the Xbox identity (user token, then XSTS)."""
    headers = {"x-xbl-contract-version": "1"}
    user = _json(
        _request(
            "POST",
            USER_AUTH_URL,
            headers=headers,
            json={
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType": "JWT",
                "Properties": {
                    "AuthMethod": "RPS",
                    "SiteName": "user.auth.xboxlive.com",
                    "RpsTicket": f"d={access_token}",
                },
            },
        ),
        "Xbox user token request",
    )
    response = _request(
        "POST",
        XSTS_URL,
        headers=headers,
        json={
            "RelyingParty": "http://xboxlive.com",
            "TokenType": "JWT",
            "Properties": {"UserTokens": [user.get("Token")], "SandboxId": "RETAIL"},
        },
    )
    if response.status_code == 401:
        try:
            code = response.json().get("XErr")
        except (ValueError, AttributeError):
            code = None
        raise XboxError(XSTS_ERRORS.get(code, "Xbox Live refused this Microsoft account"))
    body = _json(response, "Xbox authorization")
    try:
        claims = body["DisplayClaims"]["xui"][0]
        return XboxSession(str(claims["xid"]), str(claims["gtg"]), str(claims["uhs"]), str(body["Token"]))
    except (KeyError, IndexError, TypeError) as exc:
        raise XboxError("Xbox returned an unexpected authorization response") from exc


# ---------------------------------------------------------------------------------------------------
# library


def api_get(session: XboxSession, url: str, contract: str, what: str, **params: Any) -> Any:
    headers = {"Authorization": session.authorization, "x-xbl-contract-version": contract, "Accept-Language": "en-US"}
    return _json(_request("GET", url, params=params, headers=headers), what)


def fetch_title_history(session: XboxSession, decorations: str = DECORATIONS) -> list[dict[str, Any]]:
    """Every title the account has played (titlehub), newest first, with the requested decorations."""
    body = api_get(
        session,
        f"{TITLEHUB_URL}/users/xuid({session.xuid})/titles/titlehistory/decoration/{decorations}",
        "2",
        "Xbox title history",
        maxItems=HISTORY_LIMIT,
    )
    return [t for t in (body.get("titles") or []) if isinstance(t, dict) and t.get("titleId")]


def is_legacy(title: dict[str, Any]) -> bool:
    devices = set(title.get("devices") or [])
    return bool(devices) and devices <= LEGACY_DEVICES


def fetch_achievements(session: XboxSession, title_id: str, legacy: bool) -> list[dict[str, Any]]:
    """Every achievement of a title with this account's progress, as the dicts `replace_achievements` takes."""
    path, contract, read = (
        ("titleachievements", LEGACY_CONTRACT, _legacy_item) if legacy else ("achievements", ONE_CONTRACT, _one_item)
    )
    url = f"{ACHIEVEMENTS_URL}/users/xuid({session.xuid})/{path}"
    items: list[dict[str, Any]] = []
    token = ""
    for _ in range(MAX_ACHIEVEMENT_PAGES):
        params: dict[str, Any] = {"titleId": title_id, "maxItems": ACHIEVEMENT_PAGE}
        if token:
            params["continuationToken"] = token
        body = api_get(session, url, contract, "Xbox achievements", **params)
        items += [read(raw) for raw in body.get("achievements") or [] if isinstance(raw, dict)]
        token = (body.get("pagingInfo") or {}).get("continuationToken") or ""
        if not token:
            break
    return items


def _percent(raw: dict[str, Any]) -> float | None:
    value = (raw.get("rarity") or {}).get("currentPercentage")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(raw: dict[str, Any], earned: bool) -> str | None:
    unlocked, locked = raw.get("description"), raw.get("lockedDescription")
    return (unlocked or locked if earned else locked or unlocked) or None


def _one_item(raw: dict[str, Any]) -> dict[str, Any]:
    earned = raw.get("progressState") == "Achieved"
    icon = next((m.get("url") for m in raw.get("mediaAssets") or [] if m.get("type") == "Icon"), None)
    return {
        "achievement_id": raw.get("id"),
        "name": raw.get("name"),
        "description": _text(raw, earned),
        "icon_url": icon,
        "hidden": bool(raw.get("isSecret")),
        "earned": earned,
        "earned_at": parse_time((raw.get("progression") or {}).get("timeUnlocked")) if earned else None,
        "rarity": _percent(raw),
    }


def _legacy_item(raw: dict[str, Any]) -> dict[str, Any]:
    earned = bool(raw.get("unlocked"))
    return {
        "achievement_id": raw.get("id"),
        "name": raw.get("name"),
        "description": _text(raw, earned),
        "icon_url": None,
        "hidden": bool(raw.get("isSecret")),
        "earned": earned,
        "earned_at": parse_time(raw.get("timeUnlocked")) if earned else None,
        "rarity": _percent(raw),
    }


def fetch_minutes_played(session: XboxSession, scid: str) -> int | None:
    """The MinutesPlayed stat of a title; None when the title does not record playtime."""
    body = api_get(
        session,
        f"{USERSTATS_URL}/users/xuid({session.xuid})/scids/{scid}/stats/MinutesPlayed",
        "2",
        "Xbox playtime",
    )
    for collection in body.get("statlistscollection") or []:
        for stat in collection.get("stats") or []:
            if stat.get("name") == "MinutesPlayed":
                try:
                    return int(stat["value"])
                except (KeyError, TypeError, ValueError):
                    return None
    return None
