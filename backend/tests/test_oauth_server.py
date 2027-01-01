import base64
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from sqlalchemy import func, select, text, update

from app import auth, housekeeping, oauth_provider, oauth_server, ratelimit
from app.database import SessionLocal
from app.models import AppChange, OAuthClient, OAuthGrant, OAuthToken, User, utcnow
from app.util import pkce_challenge
from tests.helpers import expire_ephemeral_state
from tests.test_mcp import raw_post

ORIGIN = "http://localhost:8000"
RESOURCE = ORIGIN + "/mcp"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
BOTH = "gamestack:read gamestack:write"
LOOPBACK = "http://127.0.0.1/cb"
BROWSER = {"Accept": "text/html,*/*"}
SAME_ORIGIN = {"Origin": "http://localhost"}


def query_of(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def register(client, **metadata):
    ratelimit.reset()
    body = {"client_name": "Claude", "redirect_uris": [REDIRECT], **metadata}
    return client.post("/oauth/register", json=body)


def client_id_of(client, **metadata):
    response = register(client, **metadata)
    assert response.status_code == 201, response.text
    return response.json()["client_id"]


class Flow:
    def __init__(self, client_id, redirect=REDIRECT):
        self.client_id = client_id
        self.redirect = redirect
        self.verifier = secrets.token_urlsafe(48)

    def authorize_url(self, **override):
        query = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect,
            "response_type": "code",
            "code_challenge": pkce_challenge(self.verifier),
            "code_challenge_method": "S256",
            "state": "st",
            "resource": RESOURCE,
            **override,
        }
        return "/oauth/authorize?" + urlencode({k: v for k, v in query.items() if v is not None})

    def request_id(self, browser, **override):
        response = browser.get(self.authorize_url(**override))
        assert response.status_code == 302, response.text
        location = response.headers["location"]
        assert location.startswith("/connect/"), location
        return location.removeprefix("/connect/")

    def code(self, browser, access="write", **override):
        request_id = self.request_id(browser, **override)
        response = browser.post(
            f"/api/v1/connect/{request_id}", json={"approve": True, "access": access}, headers=SAME_ORIGIN
        )
        assert response.status_code == 200, response.text
        back = response.json()["redirect_to"]
        assert query_of(back)["state"] == "st" and query_of(back)["iss"] == ORIGIN
        return query_of(back)["code"]

    def exchange(self, client, issued, **override):
        form = {
            "grant_type": "authorization_code",
            "client_id": self.client_id,
            "code": issued,
            "redirect_uri": self.redirect,
            "code_verifier": self.verifier,
            "resource": RESOURCE,
            **override,
        }
        return client.post("/oauth/token", data=form)

    def tokens(self, browser, access="write", **override):
        response = self.exchange(browser, self.code(browser, access, **override))
        assert response.status_code == 200, response.text
        return response.json()

    def refresh(self, client, token, **override):
        form = {"grant_type": "refresh_token", "client_id": self.client_id, "refresh_token": token, **override}
        return client.post("/oauth/token", data=form)


@pytest.fixture
def app_client(make_client):
    return make_client()


@pytest.fixture
def flow(alice):
    return Flow(client_id_of(alice))


def grant_of(token):
    with SessionLocal() as db:
        return oauth_server.grant_for_access_token(db, token)


def count(model):
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model))


def count_pending():
    with SessionLocal() as db:
        return db.scalar(text("SELECT count(*) FROM ephemeral_state WHERE key LIKE 'connect:%'"))


def clean_up():
    with SessionLocal() as db:
        housekeeping.delete_expired(db)


def age(model, column, delta, **where):
    with SessionLocal() as db:
        statement = update(model).values({column: utcnow() - delta})
        for key, value in where.items():
            statement = statement.where(getattr(model, key) == value)
        db.execute(statement)
        db.commit()


def test_metadata_describes_the_server(alice):
    server = alice.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == ORIGIN
    assert server["token_endpoint"] == ORIGIN + "/oauth/token"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert server["authorization_response_iss_parameter_supported"] is True
    for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
        resource = alice.get(path).json()
        assert resource["resource"] == RESOURCE and resource["authorization_servers"] == [ORIGIN]


@pytest.mark.parametrize(
    "metadata",
    [
        {"token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"]},
        {"token_endpoint_auth_method": "client_secret_post", "scope": "gamestack:read offline_access"},
        {},
        {
            "client_name": "Visual Studio Code",
            "redirect_uris": [
                "https://insiders.vscode.dev/redirect",
                "https://vscode.dev/redirect",
                "http://127.0.0.1/",
                "http://127.0.0.1:33418/",
            ],
        },
    ],
)
def test_registration_always_makes_a_public_client(app_client, discord, metadata):
    response = register(app_client, **metadata)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_endpoint_auth_method"] == "none" and "client_secret" not in body
    assert body["scope"] == BOTH and body["grant_types"] == ["authorization_code", "refresh_token"]


@pytest.mark.parametrize(
    "uri",
    [
        "javascript:alert(1)",
        "data:text/html,hi",
        "cursor://anysphere/callback",
        "http://example.com/callback",
        "http://127.0.0.2/callback",
        "http://localhost.example.com/callback",
        "https://user:pass@example.com/callback",
        "https://example.com/callback#part",
        "https://example.com/" + "a" * 500,
    ],
)
def test_unsafe_redirect_uris_cannot_be_registered(app_client, discord, uri):
    response = register(app_client, redirect_uris=[uri])
    assert response.status_code == 400 and response.json()["error"] == "invalid_redirect_uri", response.text
    assert count(OAuthClient) == 0
    mixed = register(app_client, redirect_uris=[uri, REDIRECT])
    assert mixed.status_code == 201 and mixed.json()["redirect_uris"] == [REDIRECT], mixed.text
    with SessionLocal() as db:
        assert db.scalar(select(OAuthClient.redirect_uris)) == [REDIRECT]


def test_a_registration_without_redirect_uris_is_refused(app_client, discord):
    assert register(app_client, redirect_uris=None).status_code == 400
    assert count(OAuthClient) == 0


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("\u3164\u2800\u115f\uffa0", "Unnamed app"),
        ("\u0301\ufe0f\U000e0041", "Unnamed app"),
        ("  Cla\u200bude\u034f \t\n Code\u2800 ", "Claude Code"),
    ],
)
def test_invisible_characters_are_removed_from_names(app_client, discord, name, shown):
    assert register(app_client, client_name=name).json()["client_name"] == shown


def test_registration_is_capped(app_client, discord):
    five = [f"https://a.example/{n}" for n in range(5)]
    assert register(app_client, redirect_uris=five).status_code == 201
    assert register(app_client, redirect_uris=[*five, "https://a.example/5"]).status_code == 400
    named = register(app_client, client_name="x\u202e\n" + "y" * 200).json()["client_name"]
    assert len(named) == 100 and "\u202e" not in named and "\n" not in named
    assert app_client.post("/oauth/register", content=b" " * 70_000).status_code == 413
    ratelimit.reset()
    statuses = [app_client.post("/oauth/register", json={}).status_code for _ in range(11)]
    assert statuses[-1] == 429 and 429 not in statuses[:-1]


@pytest.mark.parametrize(
    ("registered", "requested", "allowed"),
    [
        ("http://127.0.0.1/cb", "http://127.0.0.1:50123/cb", True),
        ("http://localhost:1/cb", "http://localhost:2/cb", True),
        ("http://[::1]/cb", "http://[::1]:9/cb", True),
        ("http://127.0.0.1:33418", "http://127.0.0.1:5/", True),
        ("http://127.0.0.1/cb", "http://localhost/cb", False),
        ("http://localhost/cb", "http://[::1]/cb", False),
        ("http://127.0.0.1/cb", "http://127.0.0.1/other", False),
        ("http://127.0.0.1/cb", "http://127.0.0.1/cb?x=1", False),
        ("http://127.0.0.1/cb", "https://127.0.0.1/cb", False),
        ("http://127.0.0.1/cb", "http://u@127.0.0.1/cb", False),
        ("http://127.0.0.1/cb", "http://127.0.0.1/cb#f", False),
        ("https://a.example/cb", "https://a.example:444/cb", False),
        ("https://a.example/cb", "https://a.example/cb/", False),
        ("https://a.example/cb", "https://evil.example/cb", False),
        ("https://a.example/cb", "javascript:alert(1)", False),
    ],
)
def test_redirect_uri_matching(alice, registered, requested, allowed):
    flow = Flow(client_id_of(alice, redirect_uris=[registered]), requested)
    response = alice.get(flow.authorize_url())
    if allowed:
        assert response.headers["location"].startswith("/connect/"), response.text
        assert flow.exchange(alice, flow.code(alice)).status_code == 200
    else:
        assert response.status_code == 400 and "location" not in response.headers


def test_a_browser_gets_our_page_when_there_is_nowhere_safe_to_return(alice, flow):
    for url, page in (
        (Flow("nobody").authorize_url(), "/connect/unknown-app"),
        (Flow("nobody").authorize_url(response_type="token"), "/connect/unknown-app"),
        (flow.authorize_url(redirect_uri="https://evil.example/cb"), "/connect/invalid"),
        (flow.authorize_url(client_id=None), "/connect/invalid"),
    ):
        response = alice.get(url, headers=BROWSER)
        assert response.status_code == 302 and response.headers["location"] == page


BAD_AUTHORIZE_REQUESTS = [
    ({"code_challenge_method": "plain"}, "invalid_request"),
    ({"code_challenge": None}, "invalid_request"),
    ({"code_challenge": "a" * 42}, "invalid_request"),
    ({"code_challenge": "a" * 44}, "invalid_request"),
    ({"code_challenge": "a" * 42 + "="}, "invalid_request"),
    ({"state": "s" * 2049}, "invalid_request"),
    ({"resource": "https://other.example/mcp"}, "invalid_target"),
    ({"resource": "http://["}, "invalid_target"),
    ({"response_type": "token"}, "unsupported_response_type"),
]


@pytest.mark.parametrize(("override", "error"), BAD_AUTHORIZE_REQUESTS)
def test_authorize_errors_return_to_a_loopback_app_with_the_issuer(alice, override, error, caplog):
    flow = Flow(client_id_of(alice, redirect_uris=[LOOPBACK]), "http://127.0.0.1:5/cb")
    response = alice.get(flow.authorize_url(**override), headers=BROWSER)
    location = response.headers["location"]
    assert location.startswith(flow.redirect + "?"), response.text
    assert query_of(location)["error"] == error
    assert query_of(location)["iss"] == ORIGIN and query_of(location)["state"] == override.get("state", "st")
    assert response.headers["cache-control"] == "no-store"
    assert not any(record.exc_info for record in caplog.records)


@pytest.mark.parametrize(("override", "error"), BAD_AUTHORIZE_REQUESTS)
def test_authorize_errors_never_leave_for_another_site_before_approval(alice, flow, override, error):
    browser = alice.get(flow.authorize_url(**override), headers=BROWSER)
    assert browser.headers["location"] == "/connect/invalid"
    other = alice.get(flow.authorize_url(**override))
    assert other.status_code == 400 and "location" not in other.headers
    assert other.json()["error"] == error
    assert count_pending() == 0


def test_a_malformed_resource_is_refused_at_the_token_endpoint(alice, flow):
    response = flow.exchange(alice, flow.code(alice), resource="http://[")
    assert response.status_code == 400 and response.json()["error"] == "invalid_target"


def test_the_longest_state_is_accepted(alice, flow):
    assert flow.request_id(alice, state="s" * 2048)


def test_only_the_newest_pending_requests_are_kept(alice, flow, monkeypatch):
    monkeypatch.setattr(oauth_provider, "MAX_PENDING_REQUESTS", 2)
    requests = [flow.request_id(alice) for _ in range(3)]
    assert [alice.get(f"/api/v1/connect/{r}").status_code for r in requests] == [404, 200, 200]


def test_empty_query_values_survive_the_redirect(alice):
    registered = "http://127.0.0.1/cb?x=&y=1"
    flow = Flow(client_id_of(alice, redirect_uris=[registered]), registered)
    error = alice.get(flow.authorize_url(response_type="token")).headers["location"]
    assert error.startswith(registered + "&error=")
    response = alice.post(f"/api/v1/connect/{flow.request_id(alice)}", json={"approve": True}, headers=SAME_ORIGIN)
    assert response.json()["redirect_to"].startswith(registered + "&code=")


def test_a_registered_app_signs_in_and_gets_tokens(alice, app_client, flow):
    request_id = flow.request_id(alice, scope=None)
    shown = alice.get(f"/api/v1/connect/{request_id}").json()
    assert shown == {
        "client_name": "Claude",
        "verified": False,
        "redirect_host": "claude.ai",
        "loopback": False,
        "scopes": BOTH.split(),
    }
    response = flow.exchange(app_client, flow.code(alice))
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    tokens = response.json()
    assert tokens["expires_in"] == 3600 and tokens["scope"] == BOTH
    grant = grant_of(tokens["access_token"])
    assert grant.client_name == "Claude" and oauth_server.can_write(grant) and grant.last_used_at
    assert grant_of(tokens["refresh_token"]) is None
    assert grant_of(alice.cookies[auth.SESSION_COOKIE]) is None
    with SessionLocal() as db:
        stored = set(db.scalars(select(OAuthToken.token_hash)))
    assert stored.isdisjoint({tokens["access_token"], tokens["refresh_token"]})


def test_the_cli_is_built_in_and_verified(alice):
    flow = Flow("gamestack-cli", "http://127.0.0.1:51234/callback")
    shown = alice.get(f"/api/v1/connect/{flow.request_id(alice)}").json()
    assert shown["verified"] and shown["loopback"] and shown["client_name"] == "Gamestack CLI"
    first, second = flow.tokens(alice), flow.tokens(alice)
    assert grant_of(first["access_token"]) and grant_of(second["access_token"])
    apps = alice.get("/api/v1/connected-apps").json()["apps"]
    assert [(a["name"], a["verified"], a["access"]) for a in apps] == [("Gamestack CLI", True, "write")] * 2


def test_approving_a_registered_app_again_replaces_its_grant(alice, flow):
    first = flow.tokens(alice)
    second = flow.tokens(alice, access="read")
    assert grant_of(first["access_token"]) is None
    assert not oauth_server.can_write(grant_of(second["access_token"]))
    assert count(OAuthGrant) == 1


def test_oauth_tokens_do_not_work_on_the_api(app_client, alice, flow):
    token = flow.tokens(alice)["access_token"]
    response = app_client.get("/api/v1/board", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


@pytest.mark.parametrize(
    "override",
    [
        {"code_verifier": "w" * 64},
        {"redirect_uri": "https://claude.ai/other"},
        {"resource": "https://other.example/mcp"},
        {"code": "made-up"},
    ],
)
def test_bad_code_exchanges_are_refused(alice, flow, override):
    response = flow.exchange(alice, flow.code(alice), **override)
    assert response.status_code == 400, response.text
    assert count(OAuthToken) == 0


def test_a_code_belongs_to_one_app(alice, flow):
    code = flow.code(alice)
    thief = Flow(client_id_of(alice))
    thief.verifier = flow.verifier
    assert thief.exchange(alice, code).status_code == 400


def test_a_code_works_once_and_expires(alice, flow):
    code = flow.code(alice)
    assert flow.exchange(alice, code).status_code == 200
    assert flow.exchange(alice, code).json()["error"] == "invalid_grant"
    late = flow.code(alice)
    expire_ephemeral_state("oauth_code:")
    assert flow.exchange(alice, late).json()["error"] == "invalid_grant"


def test_two_exchanges_at_once_have_one_winner(alice, flow):
    for _ in range(5):
        code = flow.code(alice)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: oauth_provider._redeem_code(code), range(2)))
        assert sum(result is not None for result in results) == 1


def test_refresh_rotates_and_late_reuse_revokes_the_grant(alice, flow):
    first = flow.tokens(alice)
    second = flow.refresh(alice, first["refresh_token"])
    assert second.status_code == 200, second.text
    assert second.json()["refresh_token"] != first["refresh_token"]
    again = flow.refresh(alice, first["refresh_token"])
    assert again.status_code == 200 and grant_of(again.json()["access_token"])
    age(OAuthToken, "used_at", timedelta(seconds=61), token_hash=oauth_server.hash_token(first["refresh_token"]))
    late = flow.refresh(alice, first["refresh_token"])
    assert late.json()["error"] == "invalid_grant"
    assert grant_of(again.json()["access_token"]) is None
    assert flow.refresh(alice, second.json()["refresh_token"]).status_code == 400
    assert count(OAuthGrant) == 0 and count(OAuthToken) == 0


def test_refresh_refuses_another_app_and_another_resource(alice, flow):
    token = flow.tokens(alice)["refresh_token"]
    assert Flow(client_id_of(alice)).refresh(alice, token).status_code == 400
    assert flow.refresh(alice, token, resource="https://other.example/mcp").json()["error"] == "invalid_target"
    assert flow.refresh(alice, token).status_code == 200


def test_read_only_cannot_widen(alice, flow):
    tokens = flow.tokens(alice, access="read")
    assert tokens["scope"] == "gamestack:read"
    assert not oauth_server.can_write(grant_of(tokens["access_token"]))
    assert flow.refresh(alice, tokens["refresh_token"], scope=BOTH).json()["error"] == "invalid_scope"


def test_a_narrowed_refresh_gives_a_narrow_access_token(alice, flow):
    tokens = flow.tokens(alice)
    narrow = flow.refresh(alice, tokens["refresh_token"], scope="gamestack:read").json()
    assert not oauth_server.can_write(grant_of(narrow["access_token"]))
    assert flow.refresh(alice, narrow["refresh_token"]).json()["scope"] == BOTH


def test_approval_never_adds_write_to_a_read_request(alice, flow):
    assert flow.tokens(alice, access="write", scope="gamestack:read offline_access")["scope"] == "gamestack:read"


def test_denying_returns_access_denied_and_ends_the_request(alice, flow):
    request_id = flow.request_id(alice)
    response = alice.post(f"/api/v1/connect/{request_id}", json={"approve": False}, headers=SAME_ORIGIN)
    back = query_of(response.json()["redirect_to"])
    assert back == {"error": "access_denied", "state": "st", "iss": ORIGIN}
    assert alice.get(f"/api/v1/connect/{request_id}").status_code == 404


def test_approval_needs_a_session_and_a_same_origin_post(alice, app_client, flow):
    request_id = flow.request_id(app_client)
    path = f"/api/v1/connect/{request_id}"
    yes = {"approve": True, "access": "write"}
    assert app_client.get(path).status_code == 401
    assert app_client.post(path, json=yes).status_code == 401
    assert alice.post(path, json=yes).status_code == 403
    assert alice.post(path, json=yes, headers={"Origin": "https://evil.example"}).status_code == 403
    assert alice.post(path, json=yes, headers=SAME_ORIGIN).status_code == 200
    assert alice.post(path, json=yes, headers=SAME_ORIGIN).status_code == 404


def test_revoke_ends_the_grant(alice, app_client, flow):
    tokens = flow.tokens(alice)
    other = Flow(client_id_of(alice))
    form = {"token": tokens["refresh_token"], "client_id": other.client_id}
    assert app_client.post("/oauth/revoke", data=form).status_code == 200
    assert grant_of(tokens["access_token"])
    form["client_id"] = flow.client_id
    assert app_client.post("/oauth/revoke", data=form).status_code == 200
    assert grant_of(tokens["access_token"]) is None
    assert flow.refresh(app_client, tokens["refresh_token"]).status_code == 400
    assert app_client.post("/oauth/revoke", data=form).status_code == 200


def test_only_the_owner_sees_and_revokes_an_app(bob, alice, flow):
    token = flow.tokens(alice)["access_token"]
    with SessionLocal() as db:
        grant = db.scalar(select(OAuthGrant))
        db.add(AppChange(user_id=grant.user_id, app_name="Claude", tool="move_games", summary="Moved Hades"))
        db.commit()
    mine = alice.get("/api/v1/connected-apps").json()
    assert mine["mcp_url"] == RESOURCE
    assert [c["summary"] for c in mine["changes"]] == ["Moved Hades"]
    theirs = bob.get("/api/v1/connected-apps").json()
    assert theirs["apps"] == [] and theirs["changes"] == []
    app_id = mine["apps"][0]["id"]
    assert bob.delete(f"/api/v1/connected-apps/{app_id}", headers=SAME_ORIGIN).status_code == 404
    assert grant_of(token)
    assert alice.delete(f"/api/v1/connected-apps/{app_id}", headers=SAME_ORIGIN).status_code == 204
    assert grant_of(token) is None


def test_housekeeping_deletes_expired_tokens_and_dead_grants(alice, flow):
    cli = Flow("gamestack-cli", "http://127.0.0.1:1/callback")
    old = cli.tokens(alice)
    age(OAuthToken, "expires_at", timedelta(seconds=1))
    assert grant_of(old["access_token"]) is None
    assert cli.refresh(alice, old["refresh_token"]).status_code == 400
    assert alice.get("/api/v1/connected-apps").json()["apps"] == []
    live = flow.tokens(alice)
    assert count(OAuthGrant) == 2
    clean_up()
    assert count(OAuthGrant) == 1 and count(OAuthToken) == 2 and grant_of(live["access_token"])


def test_registering_keeps_only_the_newest_unused_apps(alice, flow, monkeypatch):
    monkeypatch.setattr(oauth_provider, "MAX_UNUSED_CLIENTS", 2)
    flow.tokens(alice)
    oldest, older = client_id_of(alice), client_id_of(alice)
    age(OAuthClient, "created_at", timedelta(days=30))
    newest = client_id_of(alice)
    age(OAuthClient, "created_at", timedelta(days=60), client_id=oldest)
    last = client_id_of(alice)
    with SessionLocal() as db:
        kept = set(db.scalars(select(OAuthClient.client_id)))
    assert kept == {flow.client_id, newest, last} and older not in kept


def test_connected_apps_show_where_an_app_returns_to(alice, flow):
    Flow("gamestack-cli", "http://127.0.0.1:1/callback").tokens(alice)
    flow.tokens(alice)
    apps = alice.get("/api/v1/connected-apps").json()["apps"]
    assert [app["redirect_host"] for app in apps] == ["claude.ai", None]


def test_approvals_at_the_same_time_leave_one_grant(alice, flow):
    with ThreadPoolExecutor(2) as pool:
        for _ in range(10):
            codes = [flow.code(alice), flow.code(alice)]
            assert all(pool.map(oauth_provider._redeem_code, codes))
            assert count(OAuthGrant) == 1


def test_deleting_the_account_removes_its_apps(alice, flow):
    token = flow.tokens(alice)["access_token"]
    pending_code = flow.code(alice)
    with SessionLocal() as db:
        user = db.scalar(select(User))
        db.add(AppChange(user_id=user.id, app_name="Claude", tool="add_game", summary="Added Hades"))
        db.commit()
        auth.delete_account(db, user)
        db.commit()
    assert grant_of(token) is None
    assert flow.exchange(alice, pending_code).status_code == 400
    assert count(OAuthGrant) == 0 and count(OAuthToken) == 0 and count(AppChange) == 0


def test_there_are_no_oauth_routes_without_sign_in(client):
    for path in (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
        "/oauth/authorize",
    ):
        assert client.get(path).status_code == 404
    for path in ("/oauth/token", "/oauth/register", "/oauth/revoke"):
        assert client.post(path).status_code == 404
    assert client.get("/api/v1/connect/x").status_code == 404
    assert client.get("/api/v1/connected-apps").json()["mcp_url"] == "http://localhost/mcp"


def test_secrets_are_hidden_in_access_logs():
    secret = base64.urlsafe_b64encode(b"very-secret-value").decode()
    for path in (
        f"/oauth/authorize?code_challenge={secret}&state={secret}",
        f"/cb?code={secret}",
        f"/connect/{secret}",
        f"/api/v1/connect/{secret}",
    ):
        record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s", (path,), None)
        auth.RedactOAuthQuery().filter(record)
        assert secret not in record.getMessage()


def test_the_approval_page_cannot_be_framed(app_client, discord):
    headers = app_client.get("/connect/abc").headers
    assert headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in headers["content-security-policy"]


def test_a_grant_revoked_during_a_request_answers_401(alice, flow, monkeypatch):
    access = flow.tokens(alice)["access_token"]
    with SessionLocal() as db:
        db.scalar(select(OAuthGrant)).last_used_at = utcnow() - timedelta(hours=1)
        db.commit()
    real_aware = oauth_server.aware

    def revoke_then_compare(value):
        with SessionLocal() as db:
            db.delete(db.scalar(select(OAuthGrant)))
            db.commit()
        return real_aware(value)

    monkeypatch.setattr(oauth_server, "aware", revoke_then_compare)

    assert raw_post({"Authorization": f"Bearer {access}"}).status_code == 401
