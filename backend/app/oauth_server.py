from __future__ import annotations

import hashlib
import secrets
import time
import unicodedata
from datetime import timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.revoke import RevocationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.server.transport_security import RequestBodyLimitMiddleware
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl, BaseModel, TypeAdapter
from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Route, request_response

from . import ephemeral, ratelimit
from .auth import SESSION_COOKIE, origin_allowed, require_user
from .config import Settings, get_settings
from .database import SessionLocal, get_db
from .models import AppChange, OAuthClient, OAuthGrant, User, aware, iso_utc, utcnow
from .models import OAuthToken as StoredToken

READ_SCOPE = "gamestack:read"
WRITE_SCOPE = "gamestack:write"
SCOPES = (READ_SCOPE, WRITE_SCOPE)
GRANT_TYPES = ["authorization_code", "refresh_token"]
ACCESS_KIND = "access"
REFRESH_KIND = "refresh"
PENDING_KIND = "connect"
CODE_KIND = "oauth_code"
CLI_CLIENT_ID = "gamestack-cli"
CLI_CLIENT_NAME = "Gamestack CLI"
CLI_REDIRECT_URI = "http://127.0.0.1/callback"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
MAX_REDIRECT_URIS = 10
MAX_REDIRECT_URI_LENGTH = 500
MAX_CLIENT_NAME = OAuthClient.name.type.length
MAX_BODY = 64 * 1024
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=90)
REUSE_LEEWAY = timedelta(seconds=60)
UNUSED_CLIENT_TTL = timedelta(days=7)
GRANT_TOUCH = timedelta(minutes=5)
PENDING_TTL = 900
CODE_TTL = 60
CHANGES_SHOWN = 50
DEV_ORIGIN = "http://localhost:8000"
RESOURCE_PATH = "/mcp"
SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
CONNECT_PAGE = "/connect/"
NO_STORE = {"Cache-Control": "no-store"}

_url = TypeAdapter(AnyUrl).validate_python


def issuer_url(settings: Settings) -> str:
    return settings.gamestack_public_origin.rstrip("/") or DEV_ORIGIN


def resource_url(settings: Settings) -> str:
    return issuer_url(settings) + RESOURCE_PATH


def resource_metadata_url(settings: Settings) -> str:
    return issuer_url(settings) + RESOURCE_METADATA_PATH + RESOURCE_PATH


def can_write(grant: OAuthGrant) -> bool:
    return WRITE_SCOPE in grant.scopes.split()


def _is_our_resource(value: str) -> bool:
    def parts(url: str) -> tuple[str, str, str, str]:
        split = urlsplit(url)
        return split.scheme.lower(), split.netloc.lower(), split.path.rstrip("/"), split.query

    return parts(value) == parts(resource_url(get_settings()))


def _scopes_for(requested: list[str]) -> list[str]:
    known = [scope for scope in requested if scope in SCOPES]
    return [READ_SCOPE] if known and WRITE_SCOPE not in known else list(SCOPES)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _find_token(db: Session, token: str, kind: str) -> StoredToken | None:
    return db.scalar(
        select(StoredToken).where(
            StoredToken.token_hash == _hash(token), StoredToken.kind == kind, StoredToken.expires_at > utcnow()
        )
    )


def grant_for_access_token(db: Session, token: str) -> OAuthGrant | None:
    stored = _find_token(db, token, ACCESS_KIND)
    grant = db.get(OAuthGrant, stored.grant_id) if stored else None
    if grant is None:
        return None
    now = utcnow()
    if grant.last_used_at is None or now - aware(grant.last_used_at) >= GRANT_TOUCH:
        grant.last_used_at = now
        db.commit()
    db.expunge(grant)
    grant.scopes = stored.scopes
    return grant


def _redirect_allowed(uri: AnyUrl) -> bool:
    if len(str(uri)) > MAX_REDIRECT_URI_LENGTH or uri.fragment is not None or uri.username or uri.password:
        return False
    return bool(uri.host) and (uri.scheme == "https" or (uri.scheme == "http" and uri.host in LOOPBACK_HOSTS))


def _redirect_key(uri: AnyUrl) -> tuple:
    port = None if uri.host in LOOPBACK_HOSTS else uri.port
    return uri.scheme, uri.host, port, uri.path or "/", uri.query


class AppClient(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        registered = [_url(str(uri)) for uri in self.redirect_uris or []]
        if redirect_uri is None and len(registered) == 1:
            return registered[0]
        if redirect_uri is not None and _redirect_allowed(redirect_uri):
            if _redirect_key(redirect_uri) in map(_redirect_key, registered):
                return redirect_uri
        raise InvalidRedirectUriError("That redirect_uri is not registered for this app")

    def validate_scope(self, requested_scope: str | None) -> list[str]:
        return _scopes_for((requested_scope or "").split())


def _app_client(client_id: str, name: str, redirect_uris: list[str]) -> AppClient:
    return AppClient(
        client_id=client_id,
        client_name=name,
        redirect_uris=redirect_uris,
        token_endpoint_auth_method="none",
        grant_types=GRANT_TYPES,
        scope=" ".join(SCOPES),
    )


def _clean_name(name: str | None) -> str:
    printable = "".join(c for c in name or "" if not unicodedata.category(c).startswith("C"))
    return " ".join(printable.split())[:MAX_CLIENT_NAME] or "Unnamed app"


def _load_client(client_id: str) -> AppClient | None:
    if client_id == CLI_CLIENT_ID:
        return _app_client(CLI_CLIENT_ID, CLI_CLIENT_NAME, [CLI_REDIRECT_URI])
    if len(client_id) > OAuthClient.client_id.type.length or "\x00" in client_id:
        return None
    with SessionLocal() as db:
        row = db.get(OAuthClient, client_id)
        return _app_client(row.client_id, row.name, row.redirect_uris) if row else None


def _save_client(client_id: str, name: str, redirect_uris: list[str]) -> None:
    with SessionLocal() as db:
        db.add(OAuthClient(client_id=client_id, name=name, redirect_uris=redirect_uris))
        db.commit()
        _purge(db)


def _purge(db: Session) -> None:
    now = utcnow()
    db.execute(delete(StoredToken).where(StoredToken.expires_at <= now))
    db.execute(delete(OAuthGrant).where(~exists().where(StoredToken.grant_id == OAuthGrant.id)))
    db.execute(
        delete(OAuthClient).where(OAuthClient.last_used_at.is_(None), OAuthClient.created_at < now - UNUSED_CLIENT_TTL)
    )
    db.commit()


def _issue_tokens(db: Session, grant: OAuthGrant, access_scopes: str, refresh_scopes: str) -> OAuthToken:
    now = utcnow()
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    for token, kind, scopes, ttl in (
        (access, ACCESS_KIND, access_scopes, ACCESS_TTL),
        (refresh, REFRESH_KIND, refresh_scopes, REFRESH_TTL),
    ):
        db.add(StoredToken(grant_id=grant.id, kind=kind, token_hash=_hash(token), scopes=scopes, expires_at=now + ttl))
    grant.last_used_at = now
    client = db.get(OAuthClient, grant.client_id)
    if client:
        client.last_used_at = now
    db.commit()
    _purge(db)
    return OAuthToken(
        access_token=access, refresh_token=refresh, expires_in=int(ACCESS_TTL.total_seconds()), scope=access_scopes
    )


def _redeem_code(code: str) -> OAuthToken | None:
    stored = ephemeral.take(ephemeral.key_for(CODE_KIND, code))
    if stored is None:
        return None
    with SessionLocal() as db:
        if db.get(User, stored["user_id"]) is None:
            return None
        client_id = stored["client_id"]
        if client_id != CLI_CLIENT_ID:
            db.execute(
                delete(OAuthGrant).where(OAuthGrant.user_id == stored["user_id"], OAuthGrant.client_id == client_id)
            )
        scopes = " ".join(stored["scopes"])
        grant = OAuthGrant(
            user_id=stored["user_id"], client_id=client_id, client_name=stored["client_name"], scopes=scopes
        )
        db.add(grant)
        db.flush()
        return _issue_tokens(db, grant, scopes, scopes)


def _rotate(refresh_token: str, scopes: list[str]) -> OAuthToken | None:
    with SessionLocal() as db:
        stored = _find_token(db, refresh_token, REFRESH_KIND)
        if stored is None:
            return None
        grant = db.scalar(select(OAuthGrant).where(OAuthGrant.id == stored.grant_id).with_for_update())
        if grant is None:
            return None
        db.refresh(stored)
        now = utcnow()
        if stored.used_at is not None and now - aware(stored.used_at) > REUSE_LEEWAY:
            db.delete(grant)
            db.commit()
            return None
        stored.used_at = stored.used_at or now
        return _issue_tokens(db, grant, " ".join(_scopes_for(scopes)), stored.scopes)


def _load_token(token: str, kind: str) -> tuple[OAuthGrant, StoredToken] | None:
    with SessionLocal() as db:
        stored = _find_token(db, token, kind)
        grant = db.get(OAuthGrant, stored.grant_id) if stored else None
        return (grant, stored) if grant else None


def _revoke_grant(grant_id: int) -> None:
    with SessionLocal() as db:
        db.execute(delete(OAuthGrant).where(OAuthGrant.id == grant_id))
        db.commit()


class Provider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    async def get_client(self, client_id: str) -> AppClient | None:
        return await anyio.to_thread.run_sync(_load_client, client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = client_info.redirect_uris or []
        if len(uris) > MAX_REDIRECT_URIS or not all(map(_redirect_allowed, uris)):
            raise RegistrationError(
                "invalid_redirect_uri",
                f"Use at most {MAX_REDIRECT_URIS} redirect URIs: https, or http on localhost, 127.0.0.1 or [::1], "
                "without user info or fragment",
            )
        client_info.client_name = _clean_name(client_info.client_name)
        client_info.token_endpoint_auth_method = "none"
        client_info.client_secret = None
        client_info.client_secret_expires_at = None
        client_info.grant_types = GRANT_TYPES
        client_info.response_types = ["code"]
        client_info.scope = " ".join(SCOPES)
        await anyio.to_thread.run_sync(
            _save_client, client_info.client_id, client_info.client_name, [str(uri) for uri in uris]
        )

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource is not None and not _is_our_resource(params.resource):
            raise AuthorizeError("invalid_target", "Unknown resource")
        request_id = secrets.token_urlsafe(32)
        pending = {
            "client_id": client.client_id,
            "client_name": client.client_name,
            "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "code_challenge": params.code_challenge,
            "state": params.state,
            "scopes": params.scopes,
        }

        def store() -> None:
            ephemeral.purge()
            ephemeral.put(ephemeral.key_for(PENDING_KIND, request_id), pending, PENDING_TTL)

        await anyio.to_thread.run_sync(store)
        return CONNECT_PAGE + request_id

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        found = await anyio.to_thread.run_sync(ephemeral.peek, ephemeral.key_for(CODE_KIND, authorization_code))
        if found is None:
            return None
        stored, seconds_left = found
        return AuthorizationCode(
            code=authorization_code,
            expires_at=time.time() + seconds_left,
            **{k: v for k, v in stored.items() if k not in ("user_id", "client_name")},
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        tokens = await anyio.to_thread.run_sync(_redeem_code, authorization_code.code)
        if tokens is None:
            raise TokenError("invalid_grant", "authorization code does not exist")
        return tokens

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        found = await anyio.to_thread.run_sync(_load_token, refresh_token, REFRESH_KIND)
        if found is None:
            return None
        grant, stored = found
        return RefreshToken(
            token=refresh_token, client_id=grant.client_id, scopes=stored.scopes.split(), subject=str(grant.id)
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        tokens = await anyio.to_thread.run_sync(_rotate, refresh_token.token, scopes)
        if tokens is None:
            raise TokenError("invalid_grant", "refresh token does not exist")
        return tokens

    async def load_access_token(self, token: str) -> AccessToken | None:
        found = await anyio.to_thread.run_sync(_load_token, token, ACCESS_KIND)
        if found is None:
            return None
        grant, stored = found
        return AccessToken(token=token, client_id=grant.client_id, scopes=stored.scopes.split(), subject=str(grant.id))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        await anyio.to_thread.run_sync(_revoke_grant, int(token.subject))


provider = Provider()
_authenticator = ClientAuthenticator(provider)
_authorization = AuthorizationHandler(provider)
_token = TokenHandler(provider, _authenticator)
_registration = RegistrationHandler(provider, ClientRegistrationOptions(enabled=True))
_revocation = RevocationHandler(provider, _authenticator)


def _server_metadata(settings: Settings) -> dict[str, Any]:
    issuer = issuer_url(settings)
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth/authorize",
        "token_endpoint": f"{issuer}/oauth/token",
        "registration_endpoint": f"{issuer}/oauth/register",
        "revocation_endpoint": f"{issuer}/oauth/revoke",
        "scopes_supported": list(SCOPES),
        "response_types_supported": ["code"],
        "grant_types_supported": GRANT_TYPES,
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "authorization_response_iss_parameter_supported": True,
    }


def _resource_metadata(settings: Settings) -> dict[str, Any]:
    return {
        "resource": resource_url(settings),
        "authorization_servers": [issuer_url(settings)],
        "scopes_supported": list(SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "Gamestack",
    }


async def server_metadata(request: StarletteRequest) -> Response:
    return JSONResponse(_server_metadata(get_settings()))


async def resource_metadata(request: StarletteRequest) -> Response:
    return JSONResponse(_resource_metadata(get_settings()))


async def authorize(request: StarletteRequest) -> Response:
    response = await _authorization.handle(request)
    location = response.headers.get("location")
    if location and not location.startswith(CONNECT_PAGE):
        response.headers["location"] = construct_redirect_uri(location, iss=issuer_url(get_settings()))
    elif response.status_code == 400 and "text/html" in request.headers.get("accept", ""):
        return RedirectResponse(CONNECT_PAGE + "invalid", status_code=302, headers=NO_STORE)
    return response


async def token(request: StarletteRequest) -> Response:
    resource = (await request.form()).get("resource")
    if resource and not _is_our_resource(str(resource)):
        return JSONResponse(
            {"error": "invalid_target", "error_description": "Unknown resource"}, status_code=400, headers=NO_STORE
        )
    return await _token.handle(request)


def _route(path: str, handler, method: str, rate: tuple[str, int] | None = None) -> Route:
    check_rate = ratelimit.limit(*rate) if rate else None

    async def endpoint(request: StarletteRequest) -> Response:
        if get_settings().gamestack_auth == "none":
            return JSONResponse({"detail": "Not found"}, status_code=404)
        if check_rate:
            await anyio.to_thread.run_sync(check_rate, request)
        return await handler(request)

    return Route(path, RequestBodyLimitMiddleware(request_response(endpoint), MAX_BODY), methods=[method])


routes = [
    _route(SERVER_METADATA_PATH, server_metadata, "GET"),
    _route(RESOURCE_METADATA_PATH, resource_metadata, "GET"),
    _route(RESOURCE_METADATA_PATH + RESOURCE_PATH, resource_metadata, "GET"),
    _route("/oauth/authorize", authorize, "GET", ("oauth_authorize", 30)),
    _route("/oauth/token", token, "POST", ("oauth_token", 60)),
    _route("/oauth/register", _registration.handle, "POST", ("oauth_register", 10)),
    _route("/oauth/revoke", _revocation.handle, "POST", ("oauth_revoke", 60)),
]


api_router = APIRouter(prefix="/api/v1", tags=["apps"])


class ConnectDecision(BaseModel):
    approve: bool
    access: Literal["read", "write"] = "read"


def _signed_in(user: User | None = Depends(require_user)) -> User:
    if user is None:
        raise HTTPException(404, "Sign-in is turned off (GAMESTACK_AUTH=none)")
    return user


def _pending_or_404(found: Any) -> Any:
    if found is None:
        raise HTTPException(404, "This request has expired. Start again from the app.")
    return found


@api_router.get("/connect/{request_id}")
def connect_request(request_id: str, response: Response, user: User = Depends(_signed_in)):
    pending, _ = _pending_or_404(ephemeral.peek(ephemeral.key_for(PENDING_KIND, request_id)))
    host = _url(pending["redirect_uri"]).host
    response.headers.update(NO_STORE)
    return {
        "client_name": pending["client_name"],
        "verified": pending["client_id"] == CLI_CLIENT_ID,
        "redirect_host": host,
        "loopback": host in LOOPBACK_HOSTS,
        "scopes": pending["scopes"],
    }


@api_router.post("/connect/{request_id}")
def decide_connect(
    request_id: str,
    payload: ConnectDecision,
    request: Request,
    response: Response,
    user: User = Depends(_signed_in),
):
    if request.cookies.get(SESSION_COOKIE) and not (request.headers.get("origin") and origin_allowed(request)):
        raise HTTPException(403, "Cross-origin request refused")
    pending = _pending_or_404(ephemeral.take(ephemeral.key_for(PENDING_KIND, request_id)))
    state = pending.pop("state")
    result = {"error": "access_denied"}
    if payload.approve:
        if payload.access == "read":
            pending["scopes"] = [READ_SCOPE]
        code = secrets.token_urlsafe(32)
        ephemeral.put(ephemeral.key_for(CODE_KIND, code), {**pending, "user_id": user.id}, CODE_TTL)
        result = {"code": code}
    response.headers.update(NO_STORE)
    return {
        "redirect_to": construct_redirect_uri(
            pending["redirect_uri"], **result, state=state, iss=issuer_url(get_settings())
        )
    }


@api_router.get("/connected-apps")
def connected_apps(request: Request, user: User | None = Depends(require_user), db: Session = Depends(get_db)):
    settings = get_settings()
    user_id = user.id if user else None
    alive = exists().where(
        StoredToken.grant_id == OAuthGrant.id, StoredToken.kind == REFRESH_KIND, StoredToken.expires_at > utcnow()
    )
    grants = db.scalars(
        select(OAuthGrant).where(OAuthGrant.user_id == user_id, alive).order_by(OAuthGrant.id.desc())
    ).all()
    changes = db.scalars(
        select(AppChange).where(AppChange.user_id == user_id).order_by(AppChange.id.desc()).limit(CHANGES_SHOWN)
    ).all()
    local = str(request.base_url).rstrip("/") + RESOURCE_PATH
    return {
        "mcp_url": resource_url(settings) if settings.gamestack_public_origin else local,
        "apps": [
            {
                "id": grant.id,
                "name": grant.client_name,
                "verified": grant.client_id == CLI_CLIENT_ID,
                "access": "write" if can_write(grant) else "read",
                "created_at": iso_utc(grant.created_at),
                "last_used_at": iso_utc(grant.last_used_at),
            }
            for grant in grants
        ],
        "changes": [
            {"id": c.id, "app": c.app_name, "summary": c.summary, "created_at": iso_utc(c.created_at)} for c in changes
        ],
    }


@api_router.delete("/connected-apps/{grant_id}", status_code=204)
def revoke_app(grant_id: int, user: User = Depends(_signed_in), db: Session = Depends(get_db)):
    grant = db.get(OAuthGrant, grant_id)
    if grant is None or grant.user_id != user.id:
        raise HTTPException(404, "App not found")
    db.delete(grant)
    db.commit()
