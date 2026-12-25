from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import AnyUrl, BaseModel, TypeAdapter
from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from . import ephemeral, ratelimit
from .auth import SESSION_COOKIE, origin_allowed, require_user
from .config import Settings, get_settings
from .database import get_db
from .models import AppChange, OAuthGrant, User, aware, iso_utc, utcnow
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
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
GRANT_TOUCH = timedelta(minutes=5)
CODE_TTL = 60
CHANGES_SHOWN = 50
DEV_ORIGIN = "http://localhost:8000"
RESOURCE_PATH = "/mcp"
SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"
NO_STORE = {"Cache-Control": "no-store"}

parse_url = TypeAdapter(AnyUrl).validate_python


def issuer_url(settings: Settings) -> str:
    return settings.gamestack_public_origin.rstrip("/") or DEV_ORIGIN


def resource_url(settings: Settings) -> str:
    return issuer_url(settings) + RESOURCE_PATH


def resource_metadata_url(settings: Settings) -> str:
    return issuer_url(settings) + RESOURCE_METADATA_PATH + RESOURCE_PATH


def can_write(grant: OAuthGrant) -> bool:
    return WRITE_SCOPE in grant.scopes.split()


def redirect_back(redirect_uri: str, **params: str | None) -> str:
    parts = urlsplit(redirect_uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    params["iss"] = issuer_url(get_settings())
    query += [(key, value) for key, value in params.items() if value is not None]
    return urlunsplit(parts._replace(query=urlencode(query)))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def find_token(db: Session, token: str, kind: str) -> StoredToken | None:
    return db.scalar(
        select(StoredToken).where(
            StoredToken.token_hash == hash_token(token), StoredToken.kind == kind, StoredToken.expires_at > utcnow()
        )
    )


def grant_for_access_token(db: Session, token: str) -> OAuthGrant | None:
    stored = find_token(db, token, ACCESS_KIND)
    grant = db.get(OAuthGrant, stored.grant_id) if stored else None
    if grant is None:
        return None
    now = utcnow()
    if grant.last_used_at is None or now - aware(grant.last_used_at) >= GRANT_TOUCH:
        touched = db.execute(update(OAuthGrant).where(OAuthGrant.id == grant.id).values(last_used_at=now))
        db.commit()
        if not touched.rowcount:
            return None
    db.expunge(grant)
    grant.scopes = stored.scopes
    return grant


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


def _require_oauth() -> None:
    if get_settings().gamestack_auth == "none":
        raise HTTPException(404, "Not found")


async def server_metadata(request: StarletteRequest) -> Response:
    _require_oauth()
    return JSONResponse(_server_metadata(get_settings()))


async def resource_metadata(request: StarletteRequest) -> Response:
    _require_oauth()
    return JSONResponse(_resource_metadata(get_settings()))


class _ProviderEndpoint:
    def __init__(self, path: str, group: str, per_minute: int) -> None:
        self.path = path
        self.check_rate = ratelimit.limit(group, per_minute)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        _require_oauth()
        await anyio.to_thread.run_sync(self.check_rate, StarletteRequest(scope))
        from .oauth_provider import endpoints

        await endpoints[self.path](scope, receive, send)


def _metadata_route(path: str, handler) -> Route:
    return Route(path, handler, methods=["GET"])


def _provider_route(path: str, method: str, group: str, per_minute: int) -> Route:
    return Route(path, _ProviderEndpoint(path, group, per_minute), methods=[method])


routes = [
    _metadata_route(SERVER_METADATA_PATH, server_metadata),
    _metadata_route(RESOURCE_METADATA_PATH, resource_metadata),
    _metadata_route(RESOURCE_METADATA_PATH + RESOURCE_PATH, resource_metadata),
    _provider_route("/oauth/authorize", "GET", "oauth_authorize", 30),
    _provider_route("/oauth/token", "POST", "oauth_token", 60),
    _provider_route("/oauth/register", "POST", "oauth_register", 10),
    _provider_route("/oauth/revoke", "POST", "oauth_revoke", 60),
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
    host = parse_url(pending["redirect_uri"]).host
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
    return {"redirect_to": redirect_back(pending["redirect_uri"], **result, state=state)}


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
                "redirect_host": grant.redirect_host,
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
