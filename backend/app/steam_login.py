"""Sign in with Steam: OpenID 2.0 against steamcommunity.com. No registration and no secret.

The browser is sent to Steam with a return URL that carries our state; Steam sends it back with a signed assertion
of the SteamID. We check that the assertion is for this request (endpoint, return URL, nonce, claimed id), then ask
Steam to verify its own signature (check_authentication), so a forged callback cannot sign anybody in.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from .config import Settings
from .util import image_host_allowed

logger = logging.getLogger("gamestack.auth")

OPENID_NS = "http://specs.openid.net/auth/2.0"
IDENTIFIER_SELECT = f"{OPENID_NS}/identifier_select"
CLAIMED_ID = re.compile(r"^https://steamcommunity\.com/openid/id/(\d{17})$")
# What Steam must have signed for the assertion to mean what we think it means.
REQUIRED_SIGNED = {"op_endpoint", "claimed_id", "identity", "return_to", "response_nonce"}
NONCE_TTL = 600  # seconds a seen nonce is remembered
NONCE_SKEW = timedelta(minutes=5)

_seen: dict[str, float] = {}
_seen_lock = threading.Lock()
_MAX_SEEN = 5000


def public_origin(settings: Settings) -> str:
    return settings.gamestack_public_origin.rstrip("/")


def return_to(settings: Settings, state: str) -> str:
    return f"{public_origin(settings)}/api/auth/steam/callback?{urlencode({'state': state})}"


def login_url(settings: Settings, state: str) -> str:
    query = urlencode(
        {
            "openid.ns": OPENID_NS,
            "openid.mode": "checkid_setup",
            "openid.return_to": return_to(settings, state),
            "openid.realm": public_origin(settings),
            "openid.identity": IDENTIFIER_SELECT,
            "openid.claimed_id": IDENTIFIER_SELECT,
        }
    )
    return f"{settings.steam_openid_url}?{query}"


def _fresh_nonce(nonce: str) -> bool:
    """Steam's nonce starts with its UTC time (2026-11-27T12:00:00Z...); old or future ones are refused."""
    try:
        issued = datetime.strptime(nonce[:20], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return abs(datetime.now(timezone.utc) - issued) <= NONCE_SKEW


def _remember_nonce(nonce: str) -> bool:
    """False if this nonce was already used within the last few minutes."""
    now = time.monotonic()
    with _seen_lock:
        for key in [k for k, expires in _seen.items() if expires < now]:
            del _seen[key]
        if nonce in _seen:
            return False
        while len(_seen) >= _MAX_SEEN:
            del _seen[next(iter(_seen))]
        _seen[nonce] = now + NONCE_TTL
    return True


def reset() -> None:
    with _seen_lock:
        _seen.clear()


def verify(http: httpx.Client, settings: Settings, params: dict[str, str], state: str) -> str | None:
    """The SteamID64 Steam vouches for, or None (the reason is logged without the assertion's contents)."""

    def refuse(reason: str) -> None:
        logger.warning("Steam sign-in refused: %s", reason)
        return None

    if params.get("openid.mode") != "id_res":
        return refuse("unexpected openid.mode")
    if params.get("openid.op_endpoint") != settings.steam_openid_url:
        return refuse("wrong op_endpoint")
    if params.get("openid.return_to") != return_to(settings, state):
        return refuse("return_to does not match the request")
    found = CLAIMED_ID.match(params.get("openid.claimed_id", ""))
    if not found:
        return refuse("claimed_id is not a Steam id")
    if params.get("openid.identity") != params["openid.claimed_id"]:
        return refuse("identity differs from claimed_id")
    if not REQUIRED_SIGNED <= set(params.get("openid.signed", "").split(",")):
        return refuse("required fields are not signed")
    nonce = params.get("openid.response_nonce", "")
    if not nonce or len(nonce) > 120 or not _fresh_nonce(nonce):
        return refuse("missing or stale response_nonce")
    if not _remember_nonce(nonce):
        return refuse("response_nonce was already used")
    check = {k: v for k, v in params.items() if k.startswith("openid.")}
    check["openid.mode"] = "check_authentication"
    try:
        answer = http.post(settings.steam_openid_url, data=check)
    except httpx.HTTPError as exc:
        return refuse(f"Steam did not answer ({type(exc).__name__})")
    if answer.status_code != 200:
        return refuse(f"check_authentication returned HTTP {answer.status_code}")
    if "is_valid:true" not in {line.strip() for line in answer.text.splitlines()}:
        return refuse("Steam says the assertion is not valid")
    return found.group(1)


def persona(http: httpx.Client, settings: Settings, steam_id: str) -> tuple[str, str | None]:
    """Name and avatar of the account. Without a server Steam Web API key, or when Steam does not answer, the name
    is the SteamID and there is no avatar."""
    if not settings.steam_api_key:
        return steam_id, None
    try:
        answer = http.get(
            f"{settings.steam_api_url}/ISteamUser/GetPlayerSummaries/v0002/",
            params={"key": settings.steam_api_key, "steamids": steam_id},
        )
        players = answer.json()["response"]["players"] if answer.status_code == 200 else []
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        players = []
    player = players[0] if players and isinstance(players[0], dict) else {}
    name = player.get("personaname")
    avatar = player.get("avatarfull")
    if isinstance(avatar, str):
        host = re.match(r"^https://([^/]+)/", avatar)
        avatar = avatar[:500] if host and image_host_allowed(host.group(1).lower()) else None
    else:
        avatar = None
    return (name[:100] if isinstance(name, str) and name else steam_id), avatar
