from __future__ import annotations

import re
import secrets
import time
import unicodedata
from datetime import timedelta
from urllib.parse import parse_qsl, urlsplit

import anyio.to_thread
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
)
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.server.transport_security import RequestBodyLimitMiddleware
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import request_response

from . import ephemeral
from .config import get_settings
from .database import SessionLocal
from .models import OAuthClient, OAuthGrant, User, aware, utcnow
from .models import OAuthToken as StoredToken
from .oauth_server import (
    ACCESS_KIND,
    CLI_CLIENT_ID,
    CODE_KIND,
    GRANT_TYPES,
    LOOPBACK_HOSTS,
    NO_STORE,
    PENDING_KIND,
    READ_SCOPE,
    REFRESH_KIND,
    SCOPES,
    WRITE_SCOPE,
    find_token,
    hash_token,
    parse_url,
    redirect_back,
    resource_url,
)

CLI_CLIENT_NAME = "Gamestack CLI"
CLI_REDIRECT_URI = "http://127.0.0.1/callback"
MAX_REDIRECT_URIS = 5
MAX_REDIRECT_URI_LENGTH = 500
MAX_STATE_LENGTH = 2048
CODE_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
MAX_CLIENT_NAME = OAuthClient.name.type.length
INVISIBLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0000-\U000e0fff]"
)
MAX_UNUSED_CLIENTS = 1000
MAX_PENDING_REQUESTS = 1000
MAX_BODY = 64 * 1024
ACCESS_TTL = timedelta(hours=1)
REFRESH_TTL = timedelta(days=90)
REUSE_LEEWAY = timedelta(seconds=60)
PENDING_TTL = 900
CONNECT_PAGE = "/connect/"


def _is_our_resource(value: str) -> bool:
    def parts(url: str) -> tuple[str, str, str, str]:
        split = urlsplit(url)
        return split.scheme.lower(), split.netloc.lower(), split.path.rstrip("/"), split.query

    try:
        return parts(value) == parts(resource_url(get_settings()))
    except ValueError:
        return False


def _scopes_for(requested: list[str]) -> list[str]:
    known = [scope for scope in requested if scope in SCOPES]
    return [READ_SCOPE] if known and WRITE_SCOPE not in known else list(SCOPES)


def _redirect_allowed(uri: AnyUrl) -> bool:
    if len(str(uri)) > MAX_REDIRECT_URI_LENGTH or uri.fragment is not None or uri.username or uri.password:
        return False
    return bool(uri.host) and (uri.scheme == "https" or (uri.scheme == "http" and uri.host in LOOPBACK_HOSTS))


def _redirect_key(uri: AnyUrl) -> tuple:
    port = None if uri.host in LOOPBACK_HOSTS else uri.port
    return uri.scheme, uri.host, port, uri.path or "/", uri.query


class AppClient(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        registered = [parse_url(str(uri)) for uri in self.redirect_uris or []]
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
    shown = "".join(
        c for c in INVISIBLE.sub("", name or "") if c.isspace() or not unicodedata.category(c).startswith("C")
    )
    cleaned = " ".join(shown.split())[:MAX_CLIENT_NAME].strip()
    readable = any(unicodedata.category(c)[0] in "LNPS" for c in cleaned)
    return cleaned if readable else "Unnamed app"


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
        db.flush()
        _drop_oldest_unused_clients(db)
        db.commit()


def _drop_oldest_unused_clients(db: Session) -> None:
    unused = OAuthClient.last_used_at.is_(None)
    excess = (
        select(OAuthClient.client_id)
        .where(unused)
        .order_by(OAuthClient.created_at.desc(), OAuthClient.client_id)
        .offset(MAX_UNUSED_CLIENTS)
        .with_for_update(skip_locked=True)
    )
    db.execute(delete(OAuthClient).where(unused, OAuthClient.client_id.in_(excess)))


def _issue_tokens(db: Session, grant: OAuthGrant, access_scopes: str, refresh_scopes: str) -> OAuthToken:
    now = utcnow()
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    for token, kind, scopes, ttl in (
        (access, ACCESS_KIND, access_scopes, ACCESS_TTL),
        (refresh, REFRESH_KIND, refresh_scopes, REFRESH_TTL),
    ):
        db.add(
            StoredToken(grant_id=grant.id, kind=kind, token_hash=hash_token(token), scopes=scopes, expires_at=now + ttl)
        )
    grant.last_used_at = now
    client = db.get(OAuthClient, grant.client_id)
    if client:
        client.last_used_at = now
    db.commit()
    return OAuthToken(
        access_token=access, refresh_token=refresh, expires_in=int(ACCESS_TTL.total_seconds()), scope=access_scopes
    )


def _redeem_code(code: str) -> OAuthToken | None:
    stored = ephemeral.take(ephemeral.key_for(CODE_KIND, code))
    if stored is None:
        return None
    with SessionLocal() as db:
        if db.scalar(select(User.id).where(User.id == stored["user_id"]).with_for_update(key_share=True)) is None:
            return None
        client_id = stored["client_id"]
        if client_id != CLI_CLIENT_ID:
            db.execute(
                delete(OAuthGrant).where(OAuthGrant.user_id == stored["user_id"], OAuthGrant.client_id == client_id)
            )
        scopes = " ".join(stored["scopes"])
        grant = OAuthGrant(
            user_id=stored["user_id"],
            client_id=client_id,
            client_name=stored["client_name"],
            redirect_host=None if client_id == CLI_CLIENT_ID else parse_url(stored["redirect_uri"]).host,
            scopes=scopes,
        )
        db.add(grant)
        db.flush()
        return _issue_tokens(db, grant, scopes, scopes)


def _rotate(refresh_token: str, scopes: list[str]) -> OAuthToken | None:
    with SessionLocal() as db:
        stored = find_token(db, refresh_token, REFRESH_KIND)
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
        stored = find_token(db, token, kind)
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
        uris = [uri for uri in client_info.redirect_uris or [] if _redirect_allowed(uri)]
        if not uris or len(uris) > MAX_REDIRECT_URIS:
            raise RegistrationError(
                "invalid_redirect_uri",
                f"Use 1 to {MAX_REDIRECT_URIS} redirect URIs of at most {MAX_REDIRECT_URI_LENGTH} characters: "
                "https, or http on localhost, 127.0.0.1 or [::1], without user info or fragment",
            )
        client_info.redirect_uris = uris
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
        if not CODE_CHALLENGE.fullmatch(params.code_challenge):
            raise AuthorizeError("invalid_request", "code_challenge must be 43 URL-safe characters")
        if len(params.state or "") > MAX_STATE_LENGTH:
            raise AuthorizeError("invalid_request", f"state must be at most {MAX_STATE_LENGTH} characters")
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
            ephemeral.keep_newest(f"{PENDING_KIND}:", MAX_PENDING_REQUESTS)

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


async def _requested_loopback_redirect(request: Request) -> str | None:
    client = await provider.get_client(request.query_params.get("client_id", ""))
    requested = request.query_params.get("redirect_uri")
    uri = client.validate_redirect_uri(parse_url(requested) if requested else None)
    return str(uri) if uri.host in LOOPBACK_HOSTS else None


async def _error_page(request: Request) -> Response:
    client_id = request.query_params.get("client_id")
    unknown = client_id and await provider.get_client(client_id) is None
    page = "unknown-app" if unknown else "invalid"
    return RedirectResponse(CONNECT_PAGE + page, status_code=302, headers=NO_STORE)


async def authorize(request: Request) -> Response:
    response = await _authorization.handle(request)
    location = response.headers.get("location")
    if location and location.startswith(CONNECT_PAGE):
        return response
    error = dict(parse_qsl(urlsplit(location).query)) if location else {}
    error = {key: value for key, value in error.items() if key in ("error", "error_description", "state")}
    if location and (loopback := await _requested_loopback_redirect(request)):
        response.headers["location"] = redirect_back(loopback, **error)
        return response
    if "text/html" in request.headers.get("accept", ""):
        return await _error_page(request)
    return JSONResponse(error, status_code=400, headers=NO_STORE) if location else response


async def token(request: Request) -> Response:
    resource = (await request.form()).get("resource")
    if resource and not _is_our_resource(str(resource)):
        return JSONResponse(
            {"error": "invalid_target", "error_description": "Unknown resource"}, status_code=400, headers=NO_STORE
        )
    return await _token.handle(request)


endpoints = {
    path: RequestBodyLimitMiddleware(request_response(handler), MAX_BODY)
    for path, handler in (
        ("/oauth/authorize", authorize),
        ("/oauth/token", token),
        ("/oauth/register", _registration.handle),
        ("/oauth/revoke", _revocation.handle),
    )
}
