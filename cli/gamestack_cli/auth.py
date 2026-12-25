import base64
import hashlib
import secrets
import time
import webbrowser
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

from . import CliError
from .callback import CallbackListener, SignInCancelled
from .config import is_loopback, origin_of

CLIENT_ID = "gamestack-cli"
READ_SCOPE = "gamestack:read"
WRITE_SCOPE = "gamestack:write"
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"
SERVER_METADATA_PATH = "/.well-known/oauth-authorization-server"
LOGIN_SECONDS = 300
REFRESH_EARLY_SECONDS = 60


@dataclass(frozen=True)
class Endpoints:
    issuer: str
    authorization: str
    token: str
    revocation: str
    resource: str


class ExpiredSignIn(CliError):
    def __init__(self):
        super().__init__("Your sign-in has expired. Run gamestack login.")


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise CliError("The server sent an answer that is not from Gamestack.")
    return data


def _own_url(origin: str, value: object) -> str:
    if not isinstance(value, str) or origin_of(value) != origin:
        raise CliError("The server points sign-in at another address. Check the server address.")
    return value


def discover(http: httpx.Client, origin: str) -> Endpoints | None:
    found = http.get(origin + RESOURCE_METADATA_PATH)
    if found.status_code == 404 and is_loopback(origin):
        return None
    if found.status_code != 200:
        raise CliError(f"{origin} does not offer Gamestack sign-in.")
    resource = _json(found)
    issuers = resource.get("authorization_servers") or [None]
    issuer = _own_url(origin, issuers[0])
    server = http.get(origin + SERVER_METADATA_PATH)
    if server.status_code != 200:
        raise CliError(f"{origin} does not offer Gamestack sign-in.")
    metadata = _json(server)
    if metadata.get("issuer") != issuer or "S256" not in metadata.get("code_challenge_methods_supported", []):
        raise CliError("The server's sign-in settings are not safe to use.")
    return Endpoints(
        issuer=issuer,
        authorization=_own_url(origin, metadata.get("authorization_endpoint")),
        token=_own_url(origin, metadata.get("token_endpoint")),
        revocation=_own_url(origin, metadata.get("revocation_endpoint")),
        resource=_own_url(origin, resource.get("resource")),
    )


def _token_request(http: httpx.Client, url: str, form: dict) -> tuple[dict | None, str | None]:
    response = http.post(url, data={"client_id": CLIENT_ID, **form})
    if response.status_code != 200:
        try:
            return None, str(response.json().get("error"))
        except (ValueError, AttributeError):
            return None, None
    data = _json(response)
    if not data.get("access_token") or not data.get("refresh_token"):
        raise CliError("The server sent no tokens.")
    return {
        "access_token": data["access_token"],
        "refresh_token": data["refresh_token"],
        "expires_at": time.time() + float(data.get("expires_in") or 0),
        "scope": data.get("scope", ""),
    }, None


def login(http: httpx.Client, endpoints: Endpoints, read_only: bool) -> dict:
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    tokens: dict = {}

    def finish(query: dict[str, str]) -> None:
        if query.get("iss") != endpoints.issuer:
            raise CliError("The sign-in answer came from another server.")
        if query.get("error") == "access_denied":
            raise SignInCancelled
        code = query.get("code")
        if not code:
            raise CliError("The server refused the sign-in.")
        issued, _ = _token_request(
            http,
            endpoints.token,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": listener.redirect_uri,
                "code_verifier": verifier,
                "resource": endpoints.resource,
            },
        )
        if issued is None:
            raise CliError("The server refused the sign-in.")
        tokens.update(
            issued,
            token_endpoint=endpoints.token,
            revocation_endpoint=endpoints.revocation,
            resource=endpoints.resource,
        )

    with CallbackListener(state, finish) as listener:
        scopes = [READ_SCOPE] if read_only else [READ_SCOPE, WRITE_SCOPE]
        query = {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": listener.redirect_uri,
            "scope": " ".join(scopes),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": endpoints.resource,
        }
        url = f"{endpoints.authorization}?{urlencode(query)}"
        print(f"Open this address to sign in:\n\n  {url}\n", flush=True)
        webbrowser.open(url)
        listener.wait(LOGIN_SECONDS)
    return tokens


def expires_soon(tokens: dict) -> bool:
    return tokens["expires_at"] - REFRESH_EARLY_SECONDS <= time.time()


def refresh(http: httpx.Client, tokens: dict) -> dict:
    issued, error = _token_request(
        http,
        tokens["token_endpoint"],
        {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "resource": tokens["resource"]},
    )
    if error == "invalid_grant":
        raise ExpiredSignIn
    if issued is None:
        raise CliError("The server could not renew your sign-in. Try again later.")
    return {**tokens, **issued}


def revoke(http: httpx.Client, tokens: dict) -> bool:
    form = {"client_id": CLIENT_ID, "token": tokens["refresh_token"], "token_type_hint": "refresh_token"}
    try:
        return http.post(tokens["revocation_endpoint"], data=form).status_code == 200
    except httpx.HTTPError:
        return False
