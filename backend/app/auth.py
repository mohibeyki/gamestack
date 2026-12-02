"""Accounts: sign-in with Discord (OAuth2 authorization code with state and PKCE), Steam (OpenID 2.0) or Xbox
(a Microsoft OAuth2 authorization code, whose tokens also read the Xbox library), sessions and the checks around them.

* `GAMESTACK_AUTH=accounts` (default): every /api route except the health probes and /api/auth/* needs a valid
  session cookie. A user is an account with one Discord, Steam and/or Xbox identity linked, and one library (a Profile
  row, created with the account).
  With GAMESTACK_SIGNUP=open (default) any identity that is not linked yet creates an account; with `invite` only a
  valid unused invite does. An identity that is already linked to an account can always sign in. Accounts are never
  merged. Admins are the accounts with a linked identity listed in GAMESTACK_ADMINS (checked on every request).
* `GAMESTACK_AUTH=none`: no sign-in; the lowest-id profile is the library (local development on loopback only).

The session cookie holds a random token; the database keeps only its SHA-256, so a copy of the database cannot be
replayed. Nothing here logs tokens, codes or the client secret, and the providers' error text is never shown to users.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from . import invites, ratelimit, steam_login, xbox
from .board import create_profile
from .config import Settings, get_settings
from .database import get_db
from .integrations import credentials_for, delete_credentials, gog_status, nintendo_status, psn_status, save_credentials
from .models import (
    Achievement,
    AuthSession,
    BoardCard,
    BoardColumn,
    DiscordAccount,
    DismissedGame,
    GogAccount,
    IntegrationCredential,
    NintendoAccount,
    PlaytimeSnapshot,
    Profile,
    PsnAccount,
    SteamAccount,
    SteamWishlistItem,
    SyncRun,
    User,
    XboxAccount,
    aware,
    iso_utc,
    utcnow,
)
from .stores import STORES
from .util import pkce_challenge

logger = logging.getLogger("gamestack.auth")

SESSION_COOKIE = "gamestack_session"
OAUTH_COOKIE = "gamestack_oauth"
INVITE_COOKIE = "gamestack_invite"
NATIVE_SCHEME = "gamestack://auth"
ONE_TIME_TTL = 60  # seconds a native sign-in code or a link ticket lives
SESSION_DAYS = 30
SESSION_TOUCH = timedelta(hours=1)  # last_seen_at (and the sliding expiry) are written at most this often
OAUTH_TTL = 600  # seconds a started sign-in may take
AUTH_HEADER = "X-Gamestack-Auth"  # on 401 answers that mean "sign in", so the UI can tell them from other 401s
OPEN_PATHS = {"/api/v1/health", "/api/v1/ready"}
STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
# Everything provider-specific that is table-shaped lives here: provider name -> (linked-account model, its external
# id column, pattern of a valid id, what to call the id in messages). A new provider is one more row, plus its
# sign-in flow, _fill_account and _look.
ACCOUNT_PROVIDERS = {
    "discord": (DiscordAccount, "discord_id", r"\d{1,32}", "<user id>"),
    "steam": (SteamAccount, "steam_id", r"\d{17}", "<17-digit SteamID64>"),
    "xbox": (XboxAccount, "xuid", r"\d{1,20}", "<xuid>"),
}
ProviderAccount = DiscordAccount | SteamAccount | XboxAccount
PROVIDERS = tuple(ACCOUNT_PROVIDERS)
# Linked accounts that are not sign-in methods: they are never accepted in GAMESTACK_ADMINS or `claim`, never counted
# by the "last sign-in method" rule, and shown under /api/auth/me `user.connections` instead of `user.providers`.
CONNECTION_MODELS = (PsnAccount, GogAccount, NintendoAccount)
_AVATAR = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

router = APIRouter(prefix="/api/auth", tags=["auth"])

_SECRET_QUERY = re.compile(r"([?&](?:code|state|invite|ticket|link_code|openid\.[\w.]+)=)[^&\s]+")
_SECRET_PATH = re.compile(r"(/invite/)[^/?\s]+")


class RedactOAuthQuery(logging.Filter):
    """uvicorn's access log prints the request path; keep OAuth codes, states, Steam assertions and invite tokens
    out of it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _SECRET_PATH.sub(r"\1<redacted>", _SECRET_QUERY.sub(r"\1<redacted>", a)) if isinstance(a, str) else a
                for a in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(RedactOAuthQuery())


class ConfigError(RuntimeError):
    """The auth settings are unusable; the message tells the operator what to change."""


# ---------------------------------------------------------------------------------------------------
# configuration


def format_account_ref(provider: str, external_id: str) -> str:
    return f"{provider}:{external_id}"


def parse_account_ref(text: str, bare_is_discord: bool = False) -> tuple[str, str]:
    """ "<provider>:<id>" (see ACCOUNT_PROVIDERS) as (provider, id); bare_is_discord reads a bare number as Discord."""
    text = text.strip()
    if bare_is_discord and text.isdigit():
        text = format_account_ref("discord", text)
    provider, _, external_id = text.partition(":")
    if provider in ACCOUNT_PROVIDERS and re.fullmatch(ACCOUNT_PROVIDERS[provider][2], external_id):
        return provider, external_id
    expected = " or ".join(f"{name}:{spec[3]}" for name, spec in ACCOUNT_PROVIDERS.items())
    raise ValueError(f"'{text}' is not {expected}")


def admin_refs(settings: Settings) -> set[tuple[str, str]]:
    """Identities listed in GAMESTACK_ADMINS."""
    return {parse_account_ref(part) for part in settings.gamestack_admins.split(",") if part.strip()}


def is_admin(db: Session, user: User | None) -> bool:
    """True when any identity linked to the user is listed in GAMESTACK_ADMINS."""
    admins = admin_refs(get_settings())
    if user is None or not admins:
        return False
    linked = {
        (name, external_id)
        for name, (model, column, _, _) in ACCOUNT_PROVIDERS.items()
        for external_id in db.scalars(select(getattr(model, column)).where(model.user_id == user.id))
    }
    return not linked.isdisjoint(admins)


def enabled_providers(settings: Settings) -> list[str]:
    """Steam needs no secret, so it is always on; Discord and Xbox need their client id and secret."""
    ready = {
        "discord": bool(settings.discord_client_id and settings.discord_client_secret),
        "xbox": bool(settings.xbox_client_id and settings.xbox_client_secret),
    }
    return [p for p in PROVIDERS if ready.get(p, True)]


def _callback_uri(settings: Settings, provider: str) -> str:
    override = getattr(settings, f"{provider}_redirect_uri", "")
    if override:
        return override
    if settings.gamestack_public_origin:
        return settings.gamestack_public_origin.rstrip("/") + f"/api/auth/{provider}/callback"
    return ""


def redirect_uri(settings: Settings) -> str:
    return _callback_uri(settings, "discord")


def xbox_redirect_uri(settings: Settings) -> str:
    return _callback_uri(settings, "xbox")


def allowed_hosts(settings: Settings) -> list[str]:
    """Host names the server answers to: the configured ones plus those of the redirect URI and public origin."""
    hosts = [part.strip().strip("[]").lower() for part in settings.gamestack_allowed_hosts.split(",") if part.strip()]
    for url in (redirect_uri(settings), settings.gamestack_public_origin):
        host = urlsplit(url).hostname
        if host and host not in hosts:
            hosts.append(host)
    return hosts


def host_patterns(settings: Settings) -> list[str]:
    """allowed_hosts() as TrustedHostMiddleware matches them (it keeps the brackets of IPv6 literals)."""
    hosts = allowed_hosts(settings)
    return hosts + [f"[{host}]" for host in hosts if ":" in host]


def trusted_origins(settings: Settings) -> set[str]:
    origins = set()
    for url in (redirect_uri(settings), settings.gamestack_public_origin):
        parts = urlsplit(url)
        if parts.scheme and parts.netloc:
            origins.add(f"{parts.scheme}://{parts.netloc}".lower())
    return origins


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_auth_config(settings: Settings) -> None:
    """Refuse to start with a configuration that would leave the API open or sign-in unusable."""
    if settings.gamestack_auth == "none":
        exposed = [host for host in allowed_hosts(settings) if not _is_loopback(host)]
        if exposed:
            raise ConfigError(
                "GAMESTACK_AUTH=none turns off sign-in and is only allowed when every allowed host is loopback, but "
                f"these are not: {', '.join(exposed)}. Remove them from GAMESTACK_ALLOWED_HOSTS (and unset "
                "DISCORD_REDIRECT_URI / GAMESTACK_PUBLIC_ORIGIN), or use GAMESTACK_AUTH=accounts."
            )
        return
    origin = urlsplit(settings.gamestack_public_origin)
    if origin.scheme not in ("http", "https") or not origin.hostname or origin.path.strip("/"):
        raise ConfigError(
            "Set GAMESTACK_PUBLIC_ORIGIN to the address people open Gamestack at, for example "
            "https://games.example.com (no path). It is the Steam sign-in realm and return URL, the base of Discord's "
            "redirect and of invite links. For local development on loopback only, set GAMESTACK_AUTH=none instead."
        )
    if bool(settings.discord_client_id) != bool(settings.discord_client_secret):
        raise ConfigError(
            "Set both DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET to enable Discord sign-in, or neither to use "
            "Steam sign-in only (see docs/DEPLOYMENT.md)."
        )
    if bool(settings.xbox_client_id) != bool(settings.xbox_client_secret):
        raise ConfigError("Set both XBOX_CLIENT_ID and XBOX_CLIENT_SECRET to enable Xbox sign-in, or neither.")
    try:
        admin_refs(settings)
    except ValueError as exc:
        raise ConfigError(f"GAMESTACK_ADMINS: {exc}") from exc


# ---------------------------------------------------------------------------------------------------
# sessions


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        path="/",
        httponly=True,
        samesite="lax",
        secure=get_settings().gamestack_cookie_secure,
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=get_settings().gamestack_cookie_secure
    )


def create_session(db: Session, user: User) -> str:
    """A new session row for the user; returns the raw token (only its hash is stored)."""
    token = secrets.token_urlsafe(32)
    now = utcnow()
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))  # housekeeping, once per sign-in
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=_hash(token),
            created_at=now,
            expires_at=now + timedelta(days=SESSION_DAYS),
            last_seen_at=now,
        )
    )
    db.commit()
    return token


def _request_token(request: Request) -> tuple[str, bool]:
    """The session token of a request and whether it came from the cookie. The cookie wins over a bearer header."""
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return cookie, True
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return (value.strip() if scheme.lower() == "bearer" else ""), False


def authenticate(request: Request, response: Response, db: Session) -> User | None:
    """The signed-in user of this request, or None. In `none` mode there is no user (and none is needed).

    An existing account always signs in, whatever GAMESTACK_SIGNUP says. To cut someone off, an admin deletes the
    account (which ends its sessions)."""
    settings = get_settings()
    if settings.gamestack_auth == "none":
        return None
    cached = getattr(request.state, "auth_user", False)
    if cached is not False:
        return cached
    user = None
    token, from_cookie = _request_token(request)
    if token:
        session = db.scalar(select(AuthSession).where(AuthSession.token_hash == _hash(token)))
        now = utcnow()
        if session is not None and aware(session.expires_at) <= now:
            db.delete(session)
            db.commit()
        elif session is not None:
            user = db.get(User, session.user_id)
            if user is not None and now - aware(session.last_seen_at) >= SESSION_TOUCH:
                session.last_seen_at = now
                session.expires_at = now + timedelta(days=SESSION_DAYS)
                db.commit()
                if from_cookie:
                    _set_session_cookie(response, token)
    request.state.auth_user = user
    return user


def optional_user(request: Request, response: Response, db: Session = Depends(get_db)) -> User | None:
    return authenticate(request, response, db)


def _sign_in_required() -> HTTPException:
    return HTTPException(401, "Sign in required", headers={AUTH_HEADER: "required"})


def require_user(user: User | None = Depends(optional_user)) -> User | None:
    """For code that needs the owner of the request. None means `none` mode (everything is open)."""
    if user is None and get_settings().gamestack_auth != "none":
        raise _sign_in_required()
    return user


def require_admin(user: User | None = Depends(require_user), db: Session = Depends(get_db)) -> User:
    if user is None or not is_admin(db, user):
        raise HTTPException(403, "Only an admin can do this")
    return user


def require_login(request: Request, response: Response, db: Session = Depends(get_db)) -> None:
    """App-wide dependency: a valid session for every /api route except the probes and /api/auth/*."""
    path = request.url.path
    if not path.startswith("/api/") or path in OPEN_PATHS or path.startswith("/api/auth/"):
        return
    if authenticate(request, response, db) is None and get_settings().gamestack_auth != "none":
        raise _sign_in_required()


# ---------------------------------------------------------------------------------------------------
# the library of a request, and deleting accounts


def current_profile(db: Session = Depends(get_db), user: User | None = Depends(require_user)) -> Profile:
    """The signed-in user's profile, created on first use. With sign-in off (`none`) it is the lowest-id profile,
    created if there is none."""
    stmt = select(Profile).order_by(Profile.id).limit(1)
    if user is not None:
        stmt = stmt.where(Profile.user_id == user.id)
    profile = db.scalar(stmt)
    if profile is None:
        try:
            profile = create_profile(db, user.id if user else None)
            db.commit()
        except IntegrityError:  # a parallel request made it first
            db.rollback()
            profile = db.scalar(stmt)
    return profile


def delete_account(db: Session, user: User) -> None:
    """Remove a user with their sessions, linked sign-ins and profile, and everything the profile owns (no commit).
    Cards go before columns (columns are RESTRICTed)."""
    for profile in db.scalars(select(Profile).where(Profile.user_id == user.id)).all():
        delete_profile(db, profile)
    for model in (AuthSession, *CONNECTION_MODELS, *(spec[0] for spec in ACCOUNT_PROVIDERS.values())):
        db.execute(delete(model).where(model.user_id == user.id))
    db.delete(user)


def delete_profile(db: Session, profile: Profile) -> None:
    for model in (
        Achievement,
        PlaytimeSnapshot,
        BoardCard,
        DismissedGame,
        BoardColumn,
        SteamWishlistItem,
        *(store.model for store in STORES),
        SyncRun,
        IntegrationCredential,
    ):
        db.execute(delete(model).where(model.profile_id == profile.id))
    db.delete(profile)


# ---------------------------------------------------------------------------------------------------
# CSRF: a browser tells us which page sent a state-changing request. Anything but this site is refused.


def origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None or request.method not in STATE_CHANGING or not request.url.path.startswith("/api/"):
        return True
    parts = urlsplit(origin)
    host = request.headers.get("host", "").lower()
    if parts.scheme in ("http", "https") and parts.netloc.lower() == host:
        return True
    return origin.lower().rstrip("/") in trusted_origins(get_settings())


async def origin_guard(request: Request, call_next):
    if not origin_allowed(request):
        return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
    return await call_next(request)


# ---------------------------------------------------------------------------------------------------
# Sign-in flows. State (and the PKCE verifier) live in a small in-memory table for ten minutes (one process), and
# the browser holds the state in an HttpOnly cookie, so a callback only completes in the browser that started it.


@dataclass
class Pending:
    provider: str
    verifier: str
    link_user_id: int | None  # set when the flow attaches the identity to this signed-in user
    native: bool
    expires: float


_pending: dict[str, Pending] = {}
_pending_lock = threading.Lock()
_MAX_PENDING = 1000


def _start(
    state: str, provider: str, verifier: str = "", link_user_id: int | None = None, native: bool = False
) -> None:
    now = time.monotonic()
    with _pending_lock:
        for key in [k for k, p in _pending.items() if p.expires < now]:
            del _pending[key]
        while len(_pending) >= _MAX_PENDING:
            del _pending[next(iter(_pending))]
        _pending[state] = Pending(provider, verifier, link_user_id, native, now + OAUTH_TTL)


def _take(state: str) -> Pending | None:
    with _pending_lock:
        pending = _pending.pop(state, None)
    return pending if pending is not None and pending.expires >= time.monotonic() else None


@dataclass
class OneTime:
    kind: str  # "login": exchanged for a session token; "link": starts a link flow; "link_result": finishes one
    user_id: int
    expires: float
    ident: "Identity | None" = None


_one_time: dict[str, OneTime] = {}


def _issue(kind: str, user_id: int, ident: "Identity | None" = None) -> str:
    now = time.monotonic()
    code = secrets.token_urlsafe(32)
    with _pending_lock:
        for key in [k for k, o in _one_time.items() if o.expires < now]:
            del _one_time[key]
        while len(_one_time) >= _MAX_PENDING:
            del _one_time[next(iter(_one_time))]
        _one_time[code] = OneTime(kind, user_id, now + ONE_TIME_TTL, ident)
    return code


def _redeem(code: str, kind: str) -> OneTime | None:
    """The entry behind a code of this kind; a code is good once."""
    with _pending_lock:
        entry = _one_time.pop(code, None)
    if entry is None or entry.kind != kind or entry.expires < time.monotonic():
        return None
    return entry


def _app_redirect(**query: str) -> RedirectResponse:
    response = RedirectResponse(f"{NATIVE_SCHEME}?{urlencode(query)}", status_code=302)
    _clear_flow_cookies(response)
    return response


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=10)


def _clear_flow_cookies(response: Response) -> None:
    response.delete_cookie(OAUTH_COOKIE, path="/api/auth")
    response.delete_cookie(INVITE_COOKIE, path="/api/auth")


def _failure(code: str, native: bool) -> RedirectResponse:
    """Back to the web page, or to the app when the flow is native."""
    if native:
        return _app_redirect(error=code)
    response = RedirectResponse(f"/?{urlencode({'auth_error': code})}", status_code=302)
    _clear_flow_cookies(response)
    return response


def _need_accounts(provider: str | None = None) -> None:
    settings = get_settings()
    if settings.gamestack_auth == "none":
        raise HTTPException(404, "Sign-in is turned off (GAMESTACK_AUTH=none)")
    if provider is not None and provider not in enabled_providers(settings):
        raise HTTPException(404, "That sign-in method is not available")


def _flow_cookie(response: Response, name: str, value: str) -> None:
    response.set_cookie(
        name,
        value,
        max_age=OAUTH_TTL,
        path="/api/auth",
        httponly=True,
        samesite="lax",
        secure=get_settings().gamestack_cookie_secure,
    )


def _begin(
    provider: str, request: Request, db: Session, link: bool, invite: str, native: bool, ticket: str, url_for
) -> Response:
    """Start a flow: remember the state, then send the browser to the provider. `url_for(state)` builds that URL."""
    link_user_id = None
    if link:
        if native:
            entry = _redeem(ticket, "link")
            link_user_id = entry.user_id if entry else None
        else:
            user = authenticate(request, Response(), db)
            link_user_id = user.id if user else None
        if link_user_id is None:
            return _failure("sign_in_required", native)
    elif invite and invites.find_valid(db, invite) is None:
        return _failure("invite_invalid", native)
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64) if provider in ("discord", "xbox") else ""
    _start(state, provider, verifier, link_user_id, native)
    response = RedirectResponse(url_for(state, verifier), status_code=302)
    _flow_cookie(response, OAUTH_COOKIE, state)
    if invite and not link:
        _flow_cookie(response, INVITE_COOKIE, invite)
    else:
        response.delete_cookie(INVITE_COOKIE, path="/api/auth")
    response.headers["Cache-Control"] = "no-store"
    return response


def _check_state(request: Request, state: str, provider: str) -> tuple[Pending | None, bool]:
    """The pending flow for a callback, only when the browser's cookie names the same state, and whether the
    browser's own flow is native (for the failure redirect). A state is good for one callback only, even a failed
    one."""
    cookie_state = request.cookies.get(OAUTH_COOKIE, "")
    pending = _take(state) if state else None
    own = _take(cookie_state) if cookie_state and cookie_state != state else pending
    native = own is not None and own.native
    if not state or not cookie_state or not hmac.compare_digest(state.encode(), cookie_state.encode()):
        return None, native
    return (pending if pending is not None and pending.provider == provider else None), native


@dataclass
class Identity:
    provider: str
    id: str
    name: str
    avatar: str | None  # Discord: the avatar hash; Steam: the avatar URL; Xbox: none
    credentials: dict | None = None  # Xbox: the tokens to store for the user's library

    @property
    def avatar_url(self) -> str | None:
        if self.provider == "discord":
            return discord_avatar_url(self.id, self.avatar)
        return self.avatar


def discord_avatar_url(discord_id: str, avatar: str | None) -> str | None:
    return f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png?size=64" if avatar else None


# -- Discord -----------------------------------------------------------------------------------------


@router.get("/discord/login", dependencies=[Depends(ratelimit.AUTH)])
def login_discord(
    request: Request,
    link: bool = False,
    invite: str = "",
    native: bool = False,
    ticket: str = "",
    db: Session = Depends(get_db),
):
    _need_accounts("discord")
    settings = get_settings()

    def url(state: str, verifier: str) -> str:
        query = urlencode(
            {
                "client_id": settings.discord_client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri(settings),
                "scope": "identify",
                "state": state,
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
                "prompt": "consent" if native else "none",
            }
        )
        return f"{settings.discord_auth_url}?{query}"

    return _begin("discord", request, db, link, invite, native, ticket, url)


def _discord_user(settings: Settings, code: str, verifier: str) -> dict | None:
    """Exchange the code and read the account. None on any upstream failure (logged without detail)."""
    try:
        with _http_client() as http:
            token = http.post(
                settings.discord_token_url,
                data={
                    "client_id": settings.discord_client_id,
                    "client_secret": settings.discord_client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri(settings),
                    "code_verifier": verifier,
                },
            )
            if token.status_code != 200:
                logger.warning("Discord token exchange failed (HTTP %s)", token.status_code)
                return None
            access = token.json().get("access_token")
            if not isinstance(access, str) or not access:
                logger.warning("Discord token exchange returned no access token")
                return None
            me = http.get(f"{settings.discord_api_url}/users/@me", headers={"Authorization": f"Bearer {access}"})
            if me.status_code != 200:
                logger.warning("Discord user lookup failed (HTTP %s)", me.status_code)
                return None
            data = me.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Discord request failed (%s)", type(exc).__name__)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not data["id"].isdigit():
        logger.warning("Discord user lookup returned an unexpected answer")
        return None
    return data


@router.get("/discord/callback", dependencies=[Depends(ratelimit.AUTH)])
def callback_discord(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    _need_accounts("discord")
    pending, native = _check_state(request, state, "discord")
    if pending is None:
        return _failure("state_mismatch", native)
    if error or not code:
        return _failure("denied", pending.native)
    data = _discord_user(get_settings(), code, pending.verifier)
    if data is None:
        return _failure("discord_error", pending.native)
    avatar = data.get("avatar")
    name = str(data.get("global_name") or data.get("username") or data["id"])[:100]
    ident = Identity("discord", data["id"], name, avatar if isinstance(avatar, str) and _AVATAR.match(avatar) else None)
    return _complete(request, db, ident, pending)


# -- Steam -------------------------------------------------------------------------------------------


@router.get("/steam/login", dependencies=[Depends(ratelimit.AUTH)])
def login_steam(
    request: Request,
    link: bool = False,
    invite: str = "",
    native: bool = False,
    ticket: str = "",
    db: Session = Depends(get_db),
):
    _need_accounts("steam")
    settings = get_settings()
    return _begin(
        "steam", request, db, link, invite, native, ticket, lambda state, _: steam_login.login_url(settings, state)
    )


@router.get("/steam/callback", dependencies=[Depends(ratelimit.AUTH)])
def callback_steam(request: Request, state: str = "", db: Session = Depends(get_db)):
    _need_accounts("steam")
    pending, native = _check_state(request, state, "steam")
    if pending is None:
        return _failure("state_mismatch", native)
    params = dict(request.query_params)
    if params.get("openid.mode") == "cancel":
        return _failure("denied", pending.native)
    settings = get_settings()
    with _http_client() as http:
        steam_id = steam_login.verify(http, settings, params, state)
        if steam_id is None:
            return _failure("steam_error", pending.native)
        name, avatar = steam_login.persona(http, settings, steam_id)
    return _complete(request, db, Identity("steam", steam_id, name, avatar), pending)


# -- Xbox (Microsoft sign-in; the same tokens read the library) ------------------------------------------


@router.get("/xbox/login", dependencies=[Depends(ratelimit.AUTH)])
def login_xbox(
    request: Request,
    link: bool = False,
    invite: str = "",
    native: bool = False,
    ticket: str = "",
    db: Session = Depends(get_db),
):
    _need_accounts("xbox")
    uri = xbox_redirect_uri(get_settings())
    return _begin(
        "xbox",
        request,
        db,
        link,
        invite,
        native,
        ticket,
        lambda state, verifier: xbox.login_url(uri, state, verifier, native),
    )


@router.get("/xbox/callback", dependencies=[Depends(ratelimit.AUTH)])
def callback_xbox(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    _need_accounts("xbox")
    pending, native = _check_state(request, state, "xbox")
    if pending is None:
        return _failure("state_mismatch", native)
    if error or not code:
        return _failure("denied", pending.native)
    try:
        tokens = xbox.exchange_code(code, xbox_redirect_uri(get_settings()), pending.verifier)
        session = xbox.xbox_session(tokens["access_token"])
    except xbox.XboxError as exc:
        logger.warning("Xbox sign-in failed: %s", exc)
        return _failure(exc.reason or "xbox_error", pending.native)
    if not session.xuid.isdigit():
        return _failure("xbox_error", pending.native)
    name = session.gamertag[:100]
    ident = Identity("xbox", session.xuid, name, None, {**tokens, "gamertag": name})
    return _complete(request, db, ident, pending)


# -- both: who is this, and may they in ----------------------------------------------------------------


def find_account(db: Session, provider: str, external_id: str) -> ProviderAccount | None:
    model, column, _, _ = ACCOUNT_PROVIDERS[provider]
    return db.scalar(select(model).where(getattr(model, column) == external_id))


def _has_provider(db: Session, user_id: int, provider: str) -> bool:
    model = ACCOUNT_PROVIDERS[provider][0]
    return db.scalar(select(model.id).where(model.user_id == user_id)) is not None


def _fill_account(row: ProviderAccount, ident: Identity) -> None:
    if isinstance(row, DiscordAccount):
        row.username, row.avatar = ident.name, ident.avatar
    elif isinstance(row, XboxAccount):
        row.gamertag = ident.name
    else:
        row.persona_name, row.avatar_url = ident.name, ident.avatar


def _look(row: ProviderAccount) -> tuple[str, str | None]:
    """The name and picture a provider account would give its user."""
    if isinstance(row, DiscordAccount):
        return row.username, discord_avatar_url(row.discord_id, row.avatar)
    if isinstance(row, XboxAccount):
        return row.gamertag, None
    return row.persona_name, row.avatar_url


def _save_connection(db: Session, user_id: int, ident: Identity) -> None:
    """Keep the tokens of a sign-in that also reads a library (Xbox) with the user's profile (no commit)."""
    profile_id = db.scalar(select(Profile.id).where(Profile.user_id == user_id))
    if ident.credentials is not None and profile_id is not None:
        save_credentials(db, profile_id, ident.provider, ident.credentials, commit=False)


def add_account(db: Session, user_id: int, ident: Identity) -> None:
    model, column, _, _ = ACCOUNT_PROVIDERS[ident.provider]
    row = model(user_id=user_id, linked_at=utcnow(), **{column: ident.id})
    _fill_account(row, ident)
    db.add(row)


def after_sign_in(user_id: int, just_linked: str | None = None) -> None:
    """What to do in the background once a user has signed in; main.py sets it to the store sync check."""


def _link(db: Session, user_id: int, ident: Identity) -> str | None:
    """Attach the identity to the user and commit; the reason code when it cannot be linked."""
    account = find_account(db, ident.provider, ident.id)
    if account is not None and account.user_id != user_id:
        return "already_linked"
    if account is None:
        if _has_provider(db, user_id, ident.provider):
            return "provider_linked"
        add_account(db, user_id, ident)
    else:
        _fill_account(account, ident)
    _save_connection(db, user_id, ident)
    db.commit()
    return None


def _complete(request: Request, db: Session, ident: Identity, pending: Pending) -> RedirectResponse:
    """The provider vouched for this identity. Link it to the signed-in user, or sign in (creating the account if
    sign-up is open or an invite says so)."""
    settings = get_settings()
    account = find_account(db, ident.provider, ident.id)
    if pending.link_user_id is not None:
        if pending.native:
            return _app_redirect(link_code=_issue("link_result", pending.link_user_id, ident))
        current = authenticate(request, Response(), db)
        if current is None or current.id != pending.link_user_id:
            return _failure("sign_in_required", False)
        failure = _link(db, current.id, ident)
        if failure is not None:
            return _failure(failure, False)
        response = RedirectResponse(f"/?{urlencode({'linked': ident.provider})}", status_code=302)
        _clear_flow_cookies(response)
        user_id = current.id
        response.background = BackgroundTask(lambda: after_sign_in(user_id, ident.provider))
        return response

    now = utcnow()
    if account is not None:
        user = db.get(User, account.user_id)
        # The account's name and picture follow this provider only while they still come from it, so signing in
        # with Steam does not rename someone who is known by their Discord name.
        old_name, old_picture = _look(account)
        _fill_account(account, ident)
        if user.display_name == old_name:
            user.display_name = ident.name
        if user.avatar_url == old_picture:
            user.avatar_url = ident.avatar_url
        _save_connection(db, user.id, ident)
    else:
        invite = None
        if settings.gamestack_signup == "invite":
            token = request.cookies.get(INVITE_COOKIE, "")
            invite = invites.find_valid(db, token)
            if invite is None:
                logger.warning("Sign-in refused: %s account %s has no account or invite", ident.provider, ident.id)
                return _failure("invite_invalid" if token else "invite_required", pending.native)
        user = User(display_name=ident.name, avatar_url=ident.avatar_url, created_at=now)
        db.add(user)
        db.flush()
        add_account(db, user.id, ident)
        create_profile(db, user.id)
        _save_connection(db, user.id, ident)
        if invite is not None and not invites.consume(db, invite, user.id):
            db.rollback()
            return _failure("invite_invalid", pending.native)
    user.last_login_at = now
    db.flush()
    db.commit()

    if pending.native:
        response = _app_redirect(code=_issue("login", user.id))
    else:
        old = request.cookies.get(SESSION_COOKIE)
        if old:
            db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(old)))
        response = RedirectResponse("/", status_code=302)
        _clear_flow_cookies(response)
        _set_session_cookie(response, create_session(db, user))
    user_id = user.id
    response.background = BackgroundTask(lambda: after_sign_in(user_id))
    return response


# -- who am I, which methods exist, unlink, sign out ----------------------------------------------------


class NativeCode(BaseModel):
    code: str


@router.post("/native/exchange", dependencies=[Depends(ratelimit.AUTH)])
def native_exchange(payload: NativeCode, db: Session = Depends(get_db)):
    """The app trades the one-time code from `gamestack://auth?code=` for a session token (used as a bearer token)."""
    _need_accounts()
    entry = _redeem(payload.code, "login")
    user = db.get(User, entry.user_id) if entry is not None else None
    if user is None:
        raise HTTPException(400, "That code is invalid or expired")
    return {"token": create_session(db, user)}


@router.post("/link/start", dependencies=[Depends(ratelimit.AUTH)])
def link_start(user: User | None = Depends(optional_user)):
    """A one-time ticket that lets the app start `/{provider}/login?link=1&native=1&ticket=...` without a cookie."""
    _need_accounts()
    if user is None:
        raise _sign_in_required()
    return {"ticket": _issue("link", user.id)}


@router.post("/link/finish", dependencies=[Depends(ratelimit.AUTH)])
def link_finish(
    payload: NativeCode,
    background: BackgroundTasks,
    user: User | None = Depends(optional_user),
    db: Session = Depends(get_db),
):
    """The app finishes a native link with the `link_code` from `gamestack://auth?link_code=`. It links only for
    the user the link was started for, so a link started by someone else's ticket cannot attach this identity."""
    _need_accounts()
    if user is None:
        raise _sign_in_required()
    entry = _redeem(payload.code, "link_result")
    if entry is None:
        raise HTTPException(400, "link_code_invalid")
    if entry.user_id != user.id:
        raise HTTPException(403, "wrong_user")
    failure = _link(db, user.id, entry.ident)
    if failure is not None:
        raise HTTPException(409, failure)
    background.add_task(after_sign_in, user.id, entry.ident.provider)
    return {"linked": entry.ident.provider}


@router.get("/providers")
def providers():
    """What the sign-in screen may offer (no sign-in needed to ask)."""
    settings = get_settings()
    if settings.gamestack_auth == "none":
        return {"auth": "none", "providers": []}
    return {"auth": "accounts", "providers": enabled_providers(settings), "signup": settings.gamestack_signup}


def linked_providers(db: Session, user: User) -> dict:
    """provider -> {id, name, avatar_url, linked_at} for each linked provider, None for the others."""
    result = {}
    for name, (model, column, _, _) in ACCOUNT_PROVIDERS.items():
        row = db.scalar(select(model).where(model.user_id == user.id))
        if row is None:
            result[name] = None
        else:
            display_name, avatar_url = _look(row)
            result[name] = {
                "id": getattr(row, column),
                "name": display_name,
                "avatar_url": avatar_url,
                "linked_at": iso_utc(row.linked_at),
            }
    return result


def connections(db: Session, user: User) -> dict:
    """The user's non-sign-in connections, each None or its details:
    "psn": {online_id, avatar_url, linked_at, expires_at, needs_reconnect}
    "gog": {username, linked_at, needs_reconnect}
    "nintendo": {nickname, linked_at, needs_reconnect}.
    The stored sign-in decides whether a store is connected (a connection made before accounts were linked has no
    link row yet); the link adds the avatar and when it was linked."""
    profile_id = db.scalar(select(Profile.id).where(Profile.user_id == user.id))
    psn_link = db.scalar(select(PsnAccount).where(PsnAccount.user_id == user.id))
    gog_link = db.scalar(select(GogAccount).where(GogAccount.user_id == user.id))
    psn_creds = credentials_for(db, profile_id, "psn") if profile_id is not None else {}
    gog_creds = credentials_for(db, profile_id, "gog") if profile_id is not None else {}
    nintendo_link = db.scalar(select(NintendoAccount).where(NintendoAccount.user_id == user.id))
    nintendo_creds = credentials_for(db, profile_id, "nintendo") if profile_id is not None else {}
    result: dict = {"psn": None, "gog": None, "nintendo": None}
    if psn_creds.get("refresh_token"):
        status = psn_status(psn_creds)
        result["psn"] = {
            "online_id": status["online_id"] or (psn_link.online_id if psn_link else None) or None,
            "avatar_url": psn_link.avatar_url if psn_link else None,
            "linked_at": iso_utc(psn_link.linked_at) if psn_link else None,
            "expires_at": status["expires_at"],
            "needs_reconnect": status["needs_reconnect"],
        }
    if gog_creds.get("refresh_token"):
        status = gog_status(gog_creds)
        result["gog"] = {
            "username": status["username"] or (gog_link.username if gog_link else None) or None,
            "linked_at": iso_utc(gog_link.linked_at) if gog_link else None,
            "needs_reconnect": status["needs_reconnect"],
        }
    if nintendo_creds.get("session_token"):
        status = nintendo_status(nintendo_creds)
        result["nintendo"] = {
            "nickname": status["nickname"] or (nintendo_link.nickname if nintendo_link else None) or None,
            "linked_at": iso_utc(nintendo_link.linked_at) if nintendo_link else None,
            "needs_reconnect": status["needs_reconnect"],
        }
    return result


class DisplayName(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)


class ConfirmDelete(BaseModel):
    confirm: str


def _me_out(db: Session, user: User) -> dict:
    return {
        "auth": "accounts",
        "signup": get_settings().gamestack_signup,
        "user": {
            "id": user.id,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "is_admin": is_admin(db, user),
            "providers": linked_providers(db, user),
            "connections": connections(db, user),
        },
    }


@router.get("/me")
def me(user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    if get_settings().gamestack_auth == "none":
        return {"auth": "none", "user": None}
    if user is None:
        raise _sign_in_required()
    return _me_out(db, user)


@router.patch("/me")
def rename_me(payload: DisplayName, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    _need_accounts()
    if user is None:
        raise _sign_in_required()
    name = " ".join(_CONTROL.sub("", " ".join(payload.display_name.split())).split())
    if not name:
        raise HTTPException(400, "Enter a name")
    user.display_name = name
    db.commit()
    return _me_out(db, user)


@router.delete("/me", status_code=204)
def delete_me(payload: ConfirmDelete, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    """Delete the signed-in account with its library and everything in it. The body must repeat the display name."""
    _need_accounts()
    if user is None:
        raise _sign_in_required()
    if payload.confirm != user.display_name:
        raise HTTPException(400, "Type your account name to confirm")
    delete_account(db, user)
    db.commit()
    response = Response(status_code=204)
    _clear_session_cookie(response)
    return response


@router.delete("/{provider}", status_code=204)
def unlink(provider: str, user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    _need_accounts()
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown sign-in method")
    if user is None:
        raise _sign_in_required()
    linked = linked_providers(db, user)
    if linked[provider] is None:
        raise HTTPException(404, f"No {provider.title()} account is linked")
    if sum(1 for v in linked.values() if v is not None) < 2:
        raise HTTPException(409, "That is your only sign-in method; link another one before removing it")
    model = ACCOUNT_PROVIDERS[provider][0]
    db.execute(delete(model).where(model.user_id == user.id))
    profile_id = db.scalar(select(Profile.id).where(Profile.user_id == user.id))
    if provider == "xbox" and profile_id is not None:
        delete_credentials(db, profile_id, "xbox", commit=False)
    db.commit()
    return Response(status_code=204)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)):
    _need_accounts()
    token, _ = _request_token(request)
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(token)))
        db.commit()
    response = Response(status_code=204)
    _clear_session_cookie(response)
    return response
