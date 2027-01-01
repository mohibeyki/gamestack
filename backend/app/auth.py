from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
from dataclasses import asdict, dataclass
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import ephemeral, invites, ratelimit, steam_login, xbox
from .board import create_profile, lock_library
from .config import Settings, get_settings
from .database import get_db
from .integrations import credentials_for, gog_status, nintendo_status, psn_status, save_credentials
from .models import (
    Achievement,
    AppChange,
    AuthSession,
    BoardCard,
    BoardColumn,
    DiscordAccount,
    DismissedGame,
    GogAccount,
    IntegrationCredential,
    NintendoAccount,
    OAuthGrant,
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
from .purge import purge_store
from .stores import STORES, STORES_BY_NAME
from .util import pkce_challenge

logger = logging.getLogger("gamestack.auth")

SESSION_COOKIE = "gamestack_session"
OAUTH_COOKIE = "gamestack_oauth"
INVITE_COOKIE = "gamestack_invite"
NATIVE_SCHEME = "gamestack://auth"
ONE_TIME_TTL = 60
SESSION_DAYS = 30
SESSION_TOUCH = timedelta(hours=1)
OAUTH_KIND = "oauth"
ONE_TIME_KIND = "one_time"
OAUTH_TTL = 600
AUTH_HEADER = "X-Gamestack-Auth"
REFRESH_UPCOMING_PATH = "/api/v1/internal/refresh-upcoming"
OPEN_PATHS = {"/api/v1/health", "/api/v1/ready", REFRESH_UPCOMING_PATH}
STATE_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}


ACCOUNT_PROVIDERS = {
    "discord": (DiscordAccount, "discord_id", r"\d{1,32}", "<user id>"),
    "steam": (SteamAccount, "steam_id", r"\d{17}", "<17-digit SteamID64>"),
    "xbox": (XboxAccount, "xuid", r"\d{1,20}", "<xuid>"),
}
ProviderAccount = DiscordAccount | SteamAccount | XboxAccount
PROVIDERS = tuple(ACCOUNT_PROVIDERS)


CONNECTION_MODELS = (PsnAccount, GogAccount, NintendoAccount)
_AVATAR = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

router = APIRouter(prefix="/api/auth", tags=["auth"])

_SECRET_QUERY = re.compile(r"([?&](?:code|code_challenge|state|invite|ticket|link_code|openid\.[\w.]+)=)[^&\s]+")
_SECRET_PATH = re.compile(r"(/(?:invite|connect)/)[^/?\s]+")


class RedactOAuthQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _SECRET_PATH.sub(r"\1<redacted>", _SECRET_QUERY.sub(r"\1<redacted>", a)) if isinstance(a, str) else a
                for a in record.args
            )
        return True


logging.getLogger("uvicorn.access").addFilter(RedactOAuthQuery())


class ConfigError(RuntimeError): ...


def format_account_ref(provider: str, external_id: str) -> str:
    return f"{provider}:{external_id}"


def parse_account_ref(text: str, bare_is_discord: bool = False) -> tuple[str, str]:
    text = text.strip()
    if bare_is_discord and text.isdigit():
        text = format_account_ref("discord", text)
    provider, _, external_id = text.partition(":")
    if provider in ACCOUNT_PROVIDERS and re.fullmatch(ACCOUNT_PROVIDERS[provider][2], external_id):
        return provider, external_id
    expected = " or ".join(f"{name}:{spec[3]}" for name, spec in ACCOUNT_PROVIDERS.items())
    raise ValueError(f"'{text}' is not {expected}")


def admin_refs(settings: Settings) -> set[tuple[str, str]]:
    return {parse_account_ref(part) for part in settings.gamestack_admins.split(",") if part.strip()}


def is_admin(db: Session, user: User | None) -> bool:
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
    hosts = [part.strip().strip("[]").lower() for part in settings.gamestack_allowed_hosts.split(",") if part.strip()]
    for url in (redirect_uri(settings), settings.gamestack_public_origin):
        host = urlsplit(url).hostname
        if host and host not in hosts:
            hosts.append(host)
    if settings.serverless:
        for vercel_host in (settings.vercel_project_production_url, settings.vercel_url):
            vercel_host = vercel_host.strip().lower()
            if vercel_host and vercel_host not in hosts:
                hosts.append(vercel_host)
    return hosts


def host_patterns(settings: Settings) -> list[str]:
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
    token = secrets.token_urlsafe(32)
    now = utcnow()
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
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
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        return cookie, True
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return (value.strip() if scheme.lower() == "bearer" else ""), False


def authenticate(request: Request, response: Response, db: Session) -> User | None:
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
    if user is None and get_settings().gamestack_auth != "none":
        raise _sign_in_required()
    return user


def require_admin(user: User | None = Depends(require_user), db: Session = Depends(get_db)) -> User:
    if user is None or not is_admin(db, user):
        raise HTTPException(403, "Only an admin can do this")
    return user


def require_login(request: Request, response: Response, db: Session = Depends(get_db)) -> None:
    path = request.url.path
    if not path.startswith("/api/") or path in OPEN_PATHS or path.startswith("/api/auth/"):
        return
    if authenticate(request, response, db) is None and get_settings().gamestack_auth != "none":
        raise _sign_in_required()


def current_profile(db: Session = Depends(get_db), user: User | None = Depends(require_user)) -> Profile:
    stmt = select(Profile).order_by(Profile.id).limit(1)
    if user is not None:
        stmt = stmt.where(Profile.user_id == user.id)
    profile = db.scalar(stmt)
    if profile is None:
        try:
            profile = create_profile(db, user.id if user else None)
            db.commit()
        except IntegrityError:
            db.rollback()
            profile = db.scalar(stmt)
    return profile


def delete_account(db: Session, user: User) -> None:
    for profile in db.scalars(select(Profile).where(Profile.user_id == user.id)).all():
        delete_profile(db, profile)
    providers = (spec[0] for spec in ACCOUNT_PROVIDERS.values())
    for model in (AuthSession, OAuthGrant, AppChange, *CONNECTION_MODELS, *providers):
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


def _origin_checked(path: str) -> bool:
    return path.startswith("/api/") or path.rstrip("/") == "/mcp"


def origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is None or request.method not in STATE_CHANGING or not _origin_checked(request.url.path):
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


@dataclass
class Pending:
    provider: str
    verifier: str
    link_user_id: int | None
    native: bool


def _start(
    state: str, provider: str, verifier: str = "", link_user_id: int | None = None, native: bool = False
) -> None:
    ephemeral.purge()
    ephemeral.put(
        ephemeral.key_for(OAUTH_KIND, state), asdict(Pending(provider, verifier, link_user_id, native)), OAUTH_TTL
    )


def _take(state: str) -> Pending | None:
    stored = ephemeral.take(ephemeral.key_for(OAUTH_KIND, state))
    return Pending(**stored) if stored is not None else None


@dataclass
class OneTime:
    kind: str
    user_id: int
    ident: "Identity | None" = None


def _issue(kind: str, user_id: int, ident: "Identity | None" = None) -> str:
    code = secrets.token_urlsafe(32)
    ephemeral.put(
        ephemeral.key_for(ONE_TIME_KIND, code),
        {"kind": kind, "user_id": user_id, "ident": asdict(ident) if ident else None},
        ONE_TIME_TTL,
    )
    return code


def _redeem(code: str, kind: str) -> OneTime | None:
    stored = ephemeral.take(ephemeral.key_for(ONE_TIME_KIND, code))
    if stored is None or stored["kind"] != kind:
        return None
    ident = Identity(**stored["ident"]) if stored["ident"] else None
    return OneTime(stored["kind"], stored["user_id"], ident)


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
    avatar: str | None
    credentials: dict | None = None

    @property
    def avatar_url(self) -> str | None:
        if self.provider == "discord":
            return discord_avatar_url(self.id, self.avatar)
        return self.avatar


def discord_avatar_url(discord_id: str, avatar: str | None) -> str | None:
    return f"https://cdn.discordapp.com/avatars/{discord_id}/{avatar}.png?size=64" if avatar else None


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
    if isinstance(row, DiscordAccount):
        return row.username, discord_avatar_url(row.discord_id, row.avatar)
    if isinstance(row, XboxAccount):
        return row.gamertag, None
    return row.persona_name, row.avatar_url


def _save_connection(db: Session, user_id: int, ident: Identity) -> None:
    profile_id = db.scalar(select(Profile.id).where(Profile.user_id == user_id))
    if ident.credentials is not None and profile_id is not None:
        save_credentials(db, profile_id, ident.provider, ident.credentials, commit=False)
        xbox.forget_session(profile_id)


def add_account(db: Session, user_id: int, ident: Identity) -> None:
    model, column, _, _ = ACCOUNT_PROVIDERS[ident.provider]
    row = model(user_id=user_id, linked_at=utcnow(), **{column: ident.id})
    _fill_account(row, ident)
    db.add(row)


def after_sign_in(user_id: int, just_linked: str | None = None) -> None: ...


def _link(db: Session, user_id: int, ident: Identity) -> str | None:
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
        after_sign_in(current.id, ident.provider)
        return response

    now = utcnow()
    if account is not None:
        user = db.get(User, account.user_id)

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
    after_sign_in(user.id)
    return response


class NativeCode(BaseModel):
    code: str


@router.post("/native/exchange", dependencies=[Depends(ratelimit.AUTH)])
def native_exchange(payload: NativeCode, db: Session = Depends(get_db)):
    _need_accounts()
    entry = _redeem(payload.code, "login")
    user = db.get(User, entry.user_id) if entry is not None else None
    if user is None:
        raise HTTPException(400, "That code is invalid or expired")
    return {"token": create_session(db, user)}


@router.post("/link/start", dependencies=[Depends(ratelimit.AUTH)])
def link_start(user: User | None = Depends(optional_user)):
    _need_accounts()
    if user is None:
        raise _sign_in_required()
    return {"ticket": _issue("link", user.id)}


@router.post("/link/finish", dependencies=[Depends(ratelimit.AUTH)])
def link_finish(
    payload: NativeCode,
    user: User | None = Depends(optional_user),
    db: Session = Depends(get_db),
):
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
    after_sign_in(user.id, entry.ident.provider)
    return {"linked": entry.ident.provider}


@router.get("/providers")
def providers():
    settings = get_settings()
    if settings.gamestack_auth == "none":
        return {"auth": "none", "providers": []}
    return {"auth": "accounts", "providers": enabled_providers(settings), "signup": settings.gamestack_signup}


def linked_providers(db: Session, user: User) -> dict:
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
    profile_id = db.scalar(select(Profile.id).where(Profile.user_id == user.id))
    purged = profile_id is not None and provider in STORES_BY_NAME
    if purged:
        lock_library(db, profile_id)
    db.execute(delete(model).where(model.user_id == user.id))
    if purged:
        purge_store(db, profile_id, provider)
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
