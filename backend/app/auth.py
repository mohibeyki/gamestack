"""Accounts: sign-in with Discord (OAuth2 authorization code with state and PKCE) or Steam (OpenID 2.0), sessions
and the checks around them.

* `GAMESTACK_AUTH=accounts` (default; `discord` is the old name): every /api route except the health probes and
  /api/auth/* needs a valid session cookie. A user is an account with one Discord and/or one Steam identity linked.
  With GAMESTACK_SIGNUP=open (default) any identity that is not linked yet creates an account; with `invite` only a
  valid unused invite does. An identity that is already linked to an account can always sign in. Accounts are never
  merged. Admins are the accounts with a linked identity listed in GAMESTACK_ADMINS (checked on every request).
* `GAMESTACK_AUTH=none`: no sign-in, every profile is open (local development on loopback only).

The session cookie holds a random token; the database keeps only its SHA-256, so a copy of the database cannot be
replayed. Nothing here logs tokens, codes or the client secret, and the providers' error text is never shown to users.
"""

from __future__ import annotations

import base64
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
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import invites, ratelimit, steam_login
from .config import Settings, get_settings
from .database import get_db
from .models import AuthSession, DiscordAccount, SteamAccount, User, aware, iso_utc, utcnow

logger = logging.getLogger("gamestack.auth")

SESSION_COOKIE = "gamestack_session"
OAUTH_COOKIE = "gamestack_oauth"
INVITE_COOKIE = "gamestack_invite"
SESSION_DAYS = 30
SESSION_TOUCH = timedelta(hours=1)  # last_seen_at (and the sliding expiry) are written at most this often
OAUTH_TTL = 600  # seconds a started sign-in may take
AUTH_HEADER = "X-Gamestack-Auth"  # on 401 answers that mean "sign in", so the UI can tell them from "pick a profile"
OPEN_PATHS = {"/api/v1/health", "/api/v1/ready"}
STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
# Everything provider-specific that is table-shaped lives here: provider name -> (linked-account model, its external
# id column, pattern of a valid id, what to call the id in messages). A new provider is one more row, plus its
# sign-in flow, _fill_account and _look.
ACCOUNT_PROVIDERS = {
    "discord": (DiscordAccount, "discord_id", r"\d{1,32}", "<user id>"),
    "steam": (SteamAccount, "steam_id", r"\d{17}", "<17-digit SteamID64>"),
}
PROVIDERS = tuple(ACCOUNT_PROVIDERS)
_AVATAR = re.compile(r"^[A-Za-z0-9_]{1,64}$")

router = APIRouter(prefix="/api/auth", tags=["auth"])

_SECRET_QUERY = re.compile(r"([?&](?:code|state|invite|openid\.[\w.]+)=)[^&\s]+")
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
    """"<provider>:<id>" (see ACCOUNT_PROVIDERS) as (provider, id); bare_is_discord reads a bare number as Discord."""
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
    """Steam needs no secret, so it is always on; Discord needs its client id and secret."""
    return [p for p in PROVIDERS if p != "discord" or (settings.discord_client_id and settings.discord_client_secret)]


def redirect_uri(settings: Settings) -> str:
    if settings.discord_redirect_uri:
        return settings.discord_redirect_uri
    if settings.gamestack_public_origin:
        return settings.gamestack_public_origin.rstrip("/") + "/api/auth/callback"
    return ""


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
    if settings.gamestack_discord_allowed_ids.strip():
        logger.warning(
            "GAMESTACK_DISCORD_ALLOWED_IDS is ignored; sign-up is now controlled by GAMESTACK_SIGNUP "
            "(open or invite) and admins by GAMESTACK_ADMINS"
        )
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
    token = request.cookies.get(SESSION_COOKIE)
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
    expires: float


_pending: dict[str, Pending] = {}
_pending_lock = threading.Lock()
_MAX_PENDING = 1000


def _start(state: str, provider: str, verifier: str = "", link_user_id: int | None = None) -> None:
    now = time.monotonic()
    with _pending_lock:
        for key in [k for k, p in _pending.items() if p.expires < now]:
            del _pending[key]
        while len(_pending) >= _MAX_PENDING:
            del _pending[next(iter(_pending))]
        _pending[state] = Pending(provider, verifier, link_user_id, now + OAUTH_TTL)


def _take(state: str) -> Pending | None:
    with _pending_lock:
        pending = _pending.pop(state, None)
    return pending if pending is not None and pending.expires >= time.monotonic() else None


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=10)


def _clear_flow_cookies(response: Response) -> None:
    response.delete_cookie(OAUTH_COOKIE, path="/api/auth")
    response.delete_cookie(INVITE_COOKIE, path="/api/auth")


def _failure(code: str) -> RedirectResponse:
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


def _begin(provider: str, request: Request, db: Session, link: bool, invite: str, url_for) -> Response:
    """Start a flow: remember the state, then send the browser to the provider. `url_for(state)` builds that URL."""
    link_user_id = None
    if link:
        user = authenticate(request, Response(), db)
        if user is None:
            return _failure("sign_in_required")
        link_user_id = user.id
    elif invite and invites.find_valid(db, invite) is None:
        return _failure("invite_invalid")
    state = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(64) if provider == "discord" else ""
    _start(state, provider, verifier, link_user_id)
    response = RedirectResponse(url_for(state, verifier), status_code=302)
    _flow_cookie(response, OAUTH_COOKIE, state)
    if invite and not link:
        _flow_cookie(response, INVITE_COOKIE, invite)
    else:
        response.delete_cookie(INVITE_COOKIE, path="/api/auth")
    response.headers["Cache-Control"] = "no-store"
    return response


def _check_state(request: Request, state: str, provider: str) -> Pending | None:
    """The pending flow for a callback, only when the browser's cookie names the same state. A state is good for
    one callback only, even a failed one."""
    cookie_state = request.cookies.get(OAUTH_COOKIE, "")
    pending = _take(state) if state else None
    if cookie_state:
        _take(cookie_state)
    if not state or not cookie_state or not hmac.compare_digest(state.encode(), cookie_state.encode()):
        return None
    return pending if pending is not None and pending.provider == provider else None


@dataclass
class Identity:
    provider: str
    id: str
    name: str
    avatar: str | None  # Discord: the avatar hash; Steam: the avatar URL

    @property
    def avatar_url(self) -> str | None:
        if self.provider == "discord":
            return discord_avatar_url(self.id, self.avatar)
        return self.avatar


def discord_avatar_url(discord_id: str, avatar: str | None) -> str | None:
    return f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png?size=64" if avatar else None


# -- Discord -----------------------------------------------------------------------------------------


@router.get("/discord/login", dependencies=[Depends(ratelimit.AUTH)])
@router.get("/login", dependencies=[Depends(ratelimit.AUTH)], include_in_schema=False)  # the original address
def discord_login(request: Request, link: bool = False, invite: str = "", db: Session = Depends(get_db)):
    _need_accounts("discord")
    settings = get_settings()

    def url(state: str, verifier: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode(
            {
                "client_id": settings.discord_client_id,
                "response_type": "code",
                "redirect_uri": redirect_uri(settings),
                "scope": "identify",
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "prompt": "none",
            }
        )
        return f"{settings.discord_auth_url}?{query}"

    return _begin("discord", request, db, link, invite, url)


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
@router.get("/callback", dependencies=[Depends(ratelimit.AUTH)], include_in_schema=False)  # the registered redirect
def discord_callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    _need_accounts("discord")
    pending = _check_state(request, state, "discord")
    if pending is None:
        return _failure("state_mismatch")
    if error or not code:
        return _failure("denied")
    data = _discord_user(get_settings(), code, pending.verifier)
    if data is None:
        return _failure("discord_error")
    avatar = data.get("avatar")
    name = str(data.get("global_name") or data.get("username") or data["id"])[:100]
    ident = Identity("discord", data["id"], name, avatar if isinstance(avatar, str) and _AVATAR.match(avatar) else None)
    return _complete(request, db, ident, pending)


# -- Steam -------------------------------------------------------------------------------------------


@router.get("/steam/login", dependencies=[Depends(ratelimit.AUTH)])
def steam_login_start(request: Request, link: bool = False, invite: str = "", db: Session = Depends(get_db)):
    _need_accounts("steam")
    settings = get_settings()
    return _begin("steam", request, db, link, invite, lambda state, _: steam_login.login_url(settings, state))


@router.get("/steam/callback", dependencies=[Depends(ratelimit.AUTH)])
def steam_callback(request: Request, state: str = "", db: Session = Depends(get_db)):
    _need_accounts("steam")
    pending = _check_state(request, state, "steam")
    if pending is None:
        return _failure("state_mismatch")
    params = dict(request.query_params)
    if params.get("openid.mode") == "cancel":
        return _failure("denied")
    settings = get_settings()
    with _http_client() as http:
        steam_id = steam_login.verify(http, settings, params, state)
        if steam_id is None:
            return _failure("steam_error")
        name, avatar = steam_login.persona(http, settings, steam_id)
    return _complete(request, db, Identity("steam", steam_id, name, avatar), pending)


# -- both: who is this, and may they in ----------------------------------------------------------------


def find_account(db: Session, provider: str, external_id: str) -> DiscordAccount | SteamAccount | None:
    model, column, _, _ = ACCOUNT_PROVIDERS[provider]
    return db.scalar(select(model).where(getattr(model, column) == external_id))


def _has_provider(db: Session, user_id: int, provider: str) -> bool:
    model = ACCOUNT_PROVIDERS[provider][0]
    return db.scalar(select(model.id).where(model.user_id == user_id)) is not None


def _fill_account(row: DiscordAccount | SteamAccount, ident: Identity) -> None:
    if isinstance(row, DiscordAccount):
        row.username, row.avatar = ident.name, ident.avatar
    else:
        row.persona_name, row.avatar_url = ident.name, ident.avatar


def _look(row: DiscordAccount | SteamAccount) -> tuple[str, str | None]:
    """The name and picture a provider account would give its user."""
    if isinstance(row, DiscordAccount):
        return row.username, discord_avatar_url(row.discord_id, row.avatar)
    return row.persona_name, row.avatar_url


def add_account(db: Session, user_id: int, ident: Identity) -> None:
    model, column, _, _ = ACCOUNT_PROVIDERS[ident.provider]
    row = model(user_id=user_id, linked_at=utcnow(), **{column: ident.id})
    _fill_account(row, ident)
    db.add(row)


def _complete(request: Request, db: Session, ident: Identity, pending: Pending) -> RedirectResponse:
    """The provider vouched for this identity. Link it to the signed-in user, or sign in (creating the account if
    sign-up is open or an invite says so)."""
    from .integrations import connect_linked_steam
    from .profiles import ensure_default_profile  # both import this module

    settings = get_settings()
    account = find_account(db, ident.provider, ident.id)
    if pending.link_user_id is not None:
        current = authenticate(request, Response(), db)
        if current is None or current.id != pending.link_user_id:
            return _failure("sign_in_required")
        if account is not None and account.user_id != current.id:
            return _failure("already_linked")
        if account is None:
            if _has_provider(db, current.id, ident.provider):
                return _failure("provider_linked")
            add_account(db, current.id, ident)
        else:
            _fill_account(account, ident)
        db.commit()
        if ident.provider == "steam":
            connect_linked_steam(db, current.id, ident.id)
        response = RedirectResponse(f"/?{urlencode({'linked': ident.provider})}", status_code=302)
        _clear_flow_cookies(response)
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
    else:
        invite = None
        if settings.gamestack_signup == "invite":
            token = request.cookies.get(INVITE_COOKIE, "")
            invite = invites.find_valid(db, token)
            if invite is None:
                logger.warning("Sign-in refused: %s account %s has no account or invite", ident.provider, ident.id)
                return _failure("invite_invalid" if token else "invite_required")
        user = User(display_name=ident.name, avatar_url=ident.avatar_url, created_at=now)
        db.add(user)
        db.flush()
        add_account(db, user.id, ident)
        if invite is not None and not invites.consume(db, invite, user.id):
            db.rollback()
            return _failure("invite_invalid")
    user.last_login_at = now
    db.flush()
    ensure_default_profile(db, user)
    db.commit()
    if ident.provider == "steam":
        connect_linked_steam(db, user.id, ident.id)

    old = request.cookies.get(SESSION_COOKIE)
    if old:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(old)))
    token = create_session(db, user)
    response = RedirectResponse("/", status_code=302)
    _clear_flow_cookies(response)
    _set_session_cookie(response, token)
    return response


# -- who am I, which methods exist, unlink, sign out ----------------------------------------------------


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


@router.get("/me")
def me(user: User | None = Depends(optional_user), db: Session = Depends(get_db)):
    if get_settings().gamestack_auth == "none":
        return {"auth": "none", "user": None}
    if user is None:
        raise _sign_in_required()
    return {
        "auth": "accounts",
        "user": {
            "id": user.id,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "is_admin": is_admin(db, user),
        },
        "providers": linked_providers(db, user),
        "signup": get_settings().gamestack_signup,
    }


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
    db.commit()
    return Response(status_code=204)


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)):
    _need_accounts()
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(token)))
        db.commit()
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=get_settings().gamestack_cookie_secure
    )
    return response
