"""Accounts: Discord sign-in (OAuth2 authorization code with state and PKCE), sessions and the checks around them.

* `GAMESTACK_AUTH=discord` (default): every /api route except the health probes and /api/auth/* needs a valid
  session cookie. Only Discord user ids in GAMESTACK_DISCORD_ALLOWED_IDS can sign in; an empty list admits nobody.
* `GAMESTACK_AUTH=none`: no sign-in, every profile is open (local development on loopback only).

The session cookie holds a random token; the database keeps only its SHA-256, so a copy of the database cannot be
replayed. Nothing here logs tokens, codes or the client secret, and Discord's error text is never shown to users.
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
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import ratelimit
from .config import Settings, get_settings
from .database import get_db
from .models import AuthSession, User, aware, utcnow

logger = logging.getLogger("gamestack.auth")

SESSION_COOKIE = "gamestack_session"
OAUTH_COOKIE = "gamestack_oauth"
SESSION_DAYS = 30
SESSION_TOUCH = timedelta(hours=1)  # last_seen_at (and the sliding expiry) are written at most this often
OAUTH_TTL = 600  # seconds a started sign-in may take
AUTH_HEADER = "X-Gamestack-Auth"  # on 401 answers that mean "sign in", so the UI can tell them from "pick a profile"
OPEN_PATHS = {"/api/v1/health", "/api/v1/ready"}
STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
_AVATAR = re.compile(r"^[A-Za-z0-9_]{1,64}$")

router = APIRouter(prefix="/api/auth", tags=["auth"])

_SECRET_QUERY = re.compile(r"([?&](?:code|state)=)[^&\s]+")


class RedactOAuthQuery(logging.Filter):
    """uvicorn's access log prints the request path; keep the OAuth code and state of /api/auth/callback out of it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_SECRET_QUERY.sub(r"\1<redacted>", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(RedactOAuthQuery())


class ConfigError(RuntimeError):
    """The auth settings are unusable; the message tells the operator what to change."""


# ---------------------------------------------------------------------------------------------------
# configuration


def allowed_ids(settings: Settings) -> set[str]:
    return {part.strip() for part in settings.gamestack_discord_allowed_ids.split(",") if part.strip()}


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
    if settings.gamestack_auth == "none":
        exposed = [host for host in allowed_hosts(settings) if not _is_loopback(host)]
        if exposed:
            raise ConfigError(
                "GAMESTACK_AUTH=none turns off sign-in and is only allowed when every allowed host is loopback, but "
                f"these are not: {', '.join(exposed)}. Remove them from GAMESTACK_ALLOWED_HOSTS (and unset "
                "DISCORD_REDIRECT_URI / GAMESTACK_PUBLIC_ORIGIN), or use GAMESTACK_AUTH=discord."
            )
        return
    for name, value in (
        ("DISCORD_CLIENT_ID", settings.discord_client_id),
        ("DISCORD_CLIENT_SECRET", settings.discord_client_secret),
    ):
        if not value:
            raise ConfigError(
                f"Sign-in with Discord is required but {name} is not set. Create a Discord application and set "
                "DISCORD_CLIENT_ID, DISCORD_CLIENT_SECRET and GAMESTACK_DISCORD_ALLOWED_IDS (see docs/DEPLOYMENT.md). "
                "For local development on loopback only, set GAMESTACK_AUTH=none instead."
            )
    uri = redirect_uri(settings)
    if urlsplit(uri).scheme not in ("http", "https") or not urlsplit(uri).hostname:
        raise ConfigError(
            "Set GAMESTACK_PUBLIC_ORIGIN (for example https://games.example.com) or DISCORD_REDIRECT_URI to the "
            "address people open Gamestack at; Discord redirects back to <origin>/api/auth/callback."
        )
    if not allowed_ids(settings):
        logger.warning("GAMESTACK_DISCORD_ALLOWED_IDS is empty, so nobody can sign in")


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
    """The signed-in user of this request, or None. In `none` mode there is no user (and none is needed)."""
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
            candidate = db.get(User, session.user_id)
            # Taking someone off the allowlist ends their access immediately, whatever sessions they hold.
            if candidate is not None and candidate.discord_id in allowed_ids(settings):
                user = candidate
                if now - aware(session.last_seen_at) >= SESSION_TOUCH:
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
# OAuth: state and the PKCE verifier live in a small in-memory table for ten minutes (one process), and the
# browser holds the state in an HttpOnly cookie, so a callback only completes in the browser that started it.

_pending: dict[str, tuple[str, float]] = {}
_pending_lock = threading.Lock()
_MAX_PENDING = 1000


def _start(state: str, verifier: str) -> None:
    now = time.monotonic()
    with _pending_lock:
        for key in [k for k, (_, expires) in _pending.items() if expires < now]:
            del _pending[key]
        while len(_pending) >= _MAX_PENDING:
            del _pending[next(iter(_pending))]
        _pending[state] = (verifier, now + OAUTH_TTL)


def _take(state: str) -> str | None:
    with _pending_lock:
        verifier, expires = _pending.pop(state, ("", 0.0))
    return verifier if verifier and expires >= time.monotonic() else None


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=10)


def _failure(code: str) -> RedirectResponse:
    response = RedirectResponse(f"/?{urlencode({'auth_error': code})}", status_code=302)
    response.delete_cookie(OAUTH_COOKIE, path="/api/auth")
    return response


def _need_discord() -> None:
    if get_settings().gamestack_auth == "none":
        raise HTTPException(404, "Sign-in is turned off (GAMESTACK_AUTH=none)")


@router.get("/login", dependencies=[Depends(ratelimit.AUTH)])
def login():
    _need_discord()
    settings = get_settings()
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _start(state, verifier)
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
    response = RedirectResponse(f"{settings.discord_auth_url}?{query}", status_code=302)
    response.set_cookie(
        OAUTH_COOKIE,
        state,
        max_age=OAUTH_TTL,
        path="/api/auth",
        httponly=True,
        samesite="lax",
        secure=settings.gamestack_cookie_secure,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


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


@router.get("/callback", dependencies=[Depends(ratelimit.AUTH)])
def callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    _need_discord()
    settings = get_settings()
    cookie_state = request.cookies.get(OAUTH_COOKIE, "")
    verifier = _take(state) if state else None
    if cookie_state:
        _take(cookie_state)  # a state is good for one callback only, even a failed one
    if not state or not cookie_state or not hmac.compare_digest(state.encode(), cookie_state.encode()) or not verifier:
        return _failure("state_mismatch")
    if error or not code:
        return _failure("denied")
    data = _discord_user(settings, code, verifier)
    if data is None:
        return _failure("discord_error")
    if data["id"] not in allowed_ids(settings):
        logger.warning("Sign-in refused: Discord account %s is not on the allowlist", data["id"])
        return _failure("not_allowed")

    avatar = data.get("avatar")
    name = data.get("global_name") or data.get("username")
    now = utcnow()
    user = db.scalar(select(User).where(User.discord_id == data["id"]))
    if user is None:
        user = User(discord_id=data["id"], created_at=now)
        db.add(user)
    user.username = str(name or data["id"])[:100]
    user.avatar = avatar if isinstance(avatar, str) and _AVATAR.match(avatar) else None
    user.last_login_at = now
    db.flush()
    from .profiles import ensure_default_profile  # profiles imports this module

    ensure_default_profile(db, user)
    db.commit()

    old = request.cookies.get(SESSION_COOKIE)
    if old:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(old)))
    token = create_session(db, user)
    response = RedirectResponse("/", status_code=302)
    response.delete_cookie(OAUTH_COOKIE, path="/api/auth")
    _set_session_cookie(response, token)
    return response


def avatar_url(user: User) -> str | None:
    if not user.avatar:
        return None
    return f"https://cdn.discordapp.com/avatars/{user.discord_id}/{user.avatar}.png?size=64"


@router.get("/me")
def me(user: User | None = Depends(optional_user)):
    if get_settings().gamestack_auth == "none":
        return {"auth": "none", "user": None}
    if user is None:
        raise _sign_in_required()
    return {"auth": "discord", "user": {"id": user.id, "username": user.username, "avatar_url": avatar_url(user)}}


@router.post("/logout", status_code=204)
def logout(request: Request, db: Session = Depends(get_db)):
    _need_discord()
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(token)))
        db.commit()
    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=get_settings().gamestack_cookie_secure
    )
    return response
