"""Discord sign-in, sessions, ownership of profiles, the Origin and Host checks and the startup refusals."""

import hashlib
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, main
from app.auth import ConfigError, validate_auth_config
from app.claim_profiles import claim_profiles
from app.config import Settings, get_settings
from app.database import get_db
from app.models import AuthSession, Profile, User, utcnow
from tests.helpers import HEADER

ALICE, BOB, EVE = "111111111111111111", "222222222222222222", "333333333333333333"


class FakeDiscord:
    """Stands in for discord.com: the token endpoint and /users/@me, over httpx's MockTransport."""

    def __init__(self):
        self.users = {
            ALICE: {"id": ALICE, "username": "alice", "global_name": "Alice A", "avatar": "abc123"},
            BOB: {"id": BOB, "username": "bob", "avatar": None},
            EVE: {"id": EVE, "username": "eve"},
        }
        self.signing_in = ALICE
        self.token_status = 200
        self.token_requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/token"):
            self.token_requests.append(parse_qs(request.content.decode()))
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "secret upstream words"})
            return httpx.Response(200, json={"access_token": f"token-for-{self.signing_in}"})
        assert request.url.path.endswith("/users/@me")
        assert request.headers["authorization"] == f"Bearer token-for-{self.signing_in}"
        return httpx.Response(200, json=self.users[self.signing_in])


@pytest.fixture
def discord(settings_env, monkeypatch):
    settings_env(
        gamestack_auth="discord",
        discord_client_id="client-id",
        discord_client_secret="client-secret",
        gamestack_public_origin="http://localhost:8000",
        gamestack_discord_allowed_ids=f"{ALICE}, {BOB}",
        gamestack_cookie_secure="false",
    )
    fake = FakeDiscord()
    monkeypatch.setattr(auth, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler)))
    auth._pending.clear()
    return fake


@pytest.fixture
def make_client(factory):
    clients = []

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override

    def make():
        c = TestClient(main.app, base_url="http://localhost", follow_redirects=False)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)
    main.app.dependency_overrides.clear()


def sign_in(client, discord, discord_id=ALICE, state=None):
    discord.signing_in = discord_id
    login = client.get("/api/auth/login")
    assert login.status_code == 302
    sent = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    return client.get("/api/auth/callback", params={"code": "the-code", "state": state or sent})


def error_of(response):
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query).get("auth_error", [None])[0]


@pytest.fixture
def alice(discord, make_client):
    client = make_client()
    assert sign_in(client, discord).status_code == 302
    return client


@pytest.fixture
def bob(discord, make_client, alice):
    client = make_client()
    assert sign_in(client, discord, BOB).status_code == 302
    return client


def profile_header(client):
    profiles = client.get("/api/v1/profiles").json()["profiles"]
    return {HEADER: str(profiles[0]["id"])}


# --- the sign-in flow --------------------------------------------------------------------------


def test_login_redirects_to_discord_with_state_and_pkce(discord, make_client):
    response = make_client().get("/api/auth/login")
    assert response.status_code == 302
    url = urlsplit(response.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://discord.com/oauth2/authorize"
    assert query["client_id"] == "client-id"
    assert query["scope"] == "identify"
    assert query["redirect_uri"] == "http://localhost:8000/api/auth/callback"
    assert query["code_challenge_method"] == "S256" and len(query["code_challenge"]) == 43
    assert "client-secret" not in response.headers["location"]
    cookie = response.headers["set-cookie"]
    assert f"{auth.OAUTH_COOKIE}={query['state']}" in cookie and "HttpOnly" in cookie and "Max-Age=600" in cookie


def test_an_allowed_account_signs_in_and_gets_a_hardened_session_cookie(discord, make_client, factory, settings_env):
    client = make_client()
    discord.signing_in = ALICE
    login = client.get("/api/auth/login")
    settings_env(gamestack_cookie_secure="true")  # after the login, whose own cookie would then not be sent over http
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    response = client.get("/api/auth/callback", params={"code": "the-code", "state": state})
    assert response.status_code == 302 and response.headers["location"] == "/"
    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith(f"{auth.SESSION_COOKIE}="))
    for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", f"Max-Age={30 * 86400}"):
        assert flag in session_cookie
    token = session_cookie.split(";")[0].split("=", 1)[1]
    # PKCE: the verifier that went with the challenge reaches Discord, with the code and the secret.
    sent = discord.token_requests[0]
    assert sent["code"] == ["the-code"] and sent["client_secret"] == ["client-secret"] and sent["code_verifier"]
    with factory() as db:
        row = db.scalar(select(AuthSession))
        assert row.token_hash == hashlib.sha256(token.encode()).hexdigest() and token not in row.token_hash
        user = db.scalar(select(User))
        assert (user.discord_id, user.username, user.avatar) == (ALICE, "Alice A", "abc123")
        assert user.last_login_at is not None
        assert [p.name for p in db.scalars(select(Profile).where(Profile.user_id == user.id))] == ["Alice A"]


def test_me_reports_the_user_and_a_missing_session_is_401(alice, make_client):
    me = alice.get("/api/auth/me").json()
    assert me == {
        "auth": "discord",
        "user": {
            "id": me["user"]["id"],
            "username": "Alice A",
            "avatar_url": f"https://cdn.discordapp.com/avatars/{ALICE}/abc123.png?size=64",
        },
    }
    anonymous = make_client().get("/api/auth/me")
    assert anonymous.status_code == 401 and anonymous.headers["x-gamestack-auth"] == "required"


def test_an_account_not_on_the_allowlist_is_refused_and_not_stored(discord, make_client, factory):
    client = make_client()
    response = sign_in(client, discord, EVE)
    assert error_of(response) == "not_allowed"
    assert client.get("/api/auth/me").status_code == 401
    with factory() as db:
        assert db.scalars(select(User)).all() == [] and db.scalars(select(AuthSession)).all() == []


def test_an_empty_allowlist_admits_nobody(discord, make_client, settings_env):
    settings_env(gamestack_discord_allowed_ids="")
    assert error_of(sign_in(make_client(), discord, ALICE)) == "not_allowed"


def test_a_wrong_state_is_refused(discord, make_client, factory):
    client = make_client()
    assert error_of(sign_in(client, discord, state="forged")) == "state_mismatch"
    # No cookie at all (the callback was opened in another browser), and no prior login.
    assert error_of(make_client().get("/api/auth/callback", params={"code": "c", "state": "s"})) == "state_mismatch"
    assert discord.token_requests == []
    with factory() as db:
        assert db.scalars(select(AuthSession)).all() == []


def test_a_state_works_once(discord, make_client):
    client = make_client()
    login = client.get("/api/auth/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    first = client.get("/api/auth/callback", params={"code": "c", "state": state})
    assert first.headers["location"] == "/"
    client.cookies.set(auth.OAUTH_COOKIE, state, path="/api/auth")
    assert error_of(client.get("/api/auth/callback", params={"code": "c", "state": state})) == "state_mismatch"


def test_an_expired_sign_in_attempt_is_refused(discord, make_client, monkeypatch):
    client = make_client()
    login = client.get("/api/auth/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    clock = auth.time.monotonic() + auth.OAUTH_TTL + 1
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock)
    assert error_of(client.get("/api/auth/callback", params={"code": "c", "state": state})) == "state_mismatch"


def test_discord_failures_and_denials_never_echo_upstream_text(discord, make_client):
    discord.token_status = 400
    response = sign_in(make_client(), discord)
    assert error_of(response) == "discord_error"
    assert "secret" not in response.headers["location"]
    client = make_client()
    login = client.get("/api/auth/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    denied = client.get(
        "/api/auth/callback", params={"error": "access_denied", "error_description": "x", "state": state}
    )
    assert error_of(denied) == "denied"


# --- sessions ----------------------------------------------------------------------------------


def test_the_api_needs_a_session_except_the_probes(discord, make_client):
    client = make_client()
    for path in ("/api/v1/board", "/api/v1/profiles", "/api/v1/stats", "/api/v1/export.json", "/api/v1/nonsense"):
        response = client.get(path)
        assert response.status_code in (401, 404)
        if path != "/api/v1/nonsense":
            assert response.status_code == 401 and response.headers["x-gamestack-auth"] == "required", path
    assert client.post("/api/v1/sync/steam", headers={HEADER: "1"}).status_code == 401
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/ready").status_code == 200


def test_every_route_is_behind_the_session_check():
    from fastapi.routing import APIRoute

    def has(dependant):
        return dependant.call is auth.require_login or any(has(d) for d in dependant.dependencies)

    unguarded = [r.path for r in main.app.routes if isinstance(r, APIRoute) and not has(r.dependant)]
    assert unguarded == []


def test_a_session_works_across_requests_and_logout_ends_it(alice, factory):
    assert alice.get("/api/v1/board", headers=profile_header(alice)).status_code == 200
    token = alice.cookies.get(auth.SESSION_COOKIE)
    logout = alice.post("/api/auth/logout")
    assert logout.status_code == 204
    assert "Max-Age=0" in logout.headers["set-cookie"]
    with factory() as db:
        assert db.scalars(select(AuthSession)).all() == []
    alice.cookies.set(auth.SESSION_COOKIE, token)  # a stolen copy of the cookie is dead too
    assert alice.get("/api/v1/board", headers={HEADER: "1"}).status_code == 401


def test_an_expired_session_is_refused_and_removed(alice, factory):
    with factory() as db:
        row = db.scalar(select(AuthSession))
        row.expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert alice.get("/api/auth/me").status_code == 401
    with factory() as db:
        assert db.scalars(select(AuthSession)).all() == []


def test_the_session_slides_but_is_written_at_most_hourly(alice, factory):
    def row():
        with factory() as db:
            return db.scalar(select(AuthSession))

    first = row()
    alice.get("/api/auth/me")
    assert row().last_seen_at == first.last_seen_at  # inside the hour: nothing written
    with factory() as db:
        stale = db.scalar(select(AuthSession))
        stale.last_seen_at = utcnow() - timedelta(hours=2)
        stale.expires_at = utcnow() + timedelta(days=1)
        db.commit()
    response = alice.get("/api/auth/me")
    updated = row()
    assert updated.last_seen_at.replace(tzinfo=None) > (utcnow() - timedelta(minutes=1)).replace(tzinfo=None)
    assert updated.expires_at.replace(tzinfo=None) > (utcnow() + timedelta(days=29)).replace(tzinfo=None)
    assert auth.SESSION_COOKIE in response.headers["set-cookie"]


def test_removing_an_account_from_the_allowlist_ends_its_sessions(alice, settings_env):
    assert alice.get("/api/auth/me").status_code == 200
    settings_env(gamestack_discord_allowed_ids=BOB)
    assert alice.get("/api/auth/me").status_code == 401


def test_signing_in_again_replaces_the_old_session_and_keeps_the_profiles(discord, make_client, factory):
    client = make_client()
    sign_in(client, discord)
    sign_in(client, discord)
    with factory() as db:
        assert len(db.scalars(select(AuthSession)).all()) == 1
        assert len(db.scalars(select(Profile)).all()) == 1


# --- ownership ---------------------------------------------------------------------------------


def test_profiles_belong_to_their_owner(alice, bob):
    a, b = profile_header(alice), profile_header(bob)
    assert a != b
    assert [p["name"] for p in alice.get("/api/v1/profiles").json()["profiles"]] == ["Alice A"]
    assert [p["name"] for p in bob.get("/api/v1/profiles").json()["profiles"]] == ["bob"]
    assert alice.get("/api/v1/board", headers=a).status_code == 200
    # Someone else's profile, and one that does not exist, look the same.
    assert alice.get("/api/v1/board", headers=b).status_code == 404
    assert alice.get("/api/v1/board", headers={HEADER: "9999"}).status_code == 404
    assert alice.get("/api/v1/board", headers={}).status_code == 401  # no choice made yet: the picker
    for method, path in (("PUT", "/api/v1/integrations/igdb"), ("POST", "/api/v1/sync/steam")):
        assert alice.request(method, path, headers=b, json={}).status_code == 404
    assert alice.get("/api/v1/export.json", headers=b).status_code == 404


def test_profile_routes_only_touch_the_callers_own(alice, bob, factory):
    bobs = bob.get("/api/v1/profiles").json()["profiles"][0]["id"]
    assert alice.patch(f"/api/v1/profiles/{bobs}", json={"name": "Hacked"}).status_code == 404
    assert alice.delete(f"/api/v1/profiles/{bobs}").status_code == 404
    with factory() as db:
        assert db.get(Profile, bobs).name == "bob"
    created = alice.post("/api/v1/profiles", json={"name": "bob"})  # the same name as Bob's: no clash across owners
    assert created.status_code == 201
    assert alice.post("/api/v1/profiles", json={"name": "BOB"}).status_code == 409
    with factory() as db:
        assert db.get(Profile, created.json()["id"]).user_id == db.scalar(
            select(User.id).where(User.discord_id == ALICE)
        )
    assert alice.patch(f"/api/v1/profiles/{created.json()['id']}", json={"name": "Second"}).json()["name"] == "Second"
    assert alice.delete(f"/api/v1/profiles/{created.json()['id']}").status_code == 204
    # Even the last one may go: the picker offers to create a new one.
    assert alice.delete(f"/api/v1/profiles/{profile_header(alice)[HEADER]}").status_code == 204
    assert alice.get("/api/v1/profiles").json() == {"profiles": []}
    assert [p["name"] for p in bob.get("/api/v1/profiles").json()["profiles"]] == ["bob"]


def test_unowned_profiles_are_inaccessible_until_claimed(alice, factory):
    with factory() as db:
        old = Profile(name="Me", name_key="me")
        db.add(old)
        db.commit()
        old_id = old.id
    assert alice.get("/api/v1/profiles").json()["profiles"] != []
    assert old_id not in [p["id"] for p in alice.get("/api/v1/profiles").json()["profiles"]]
    assert alice.get("/api/v1/board", headers={HEADER: str(old_id)}).status_code == 404
    assert alice.delete(f"/api/v1/profiles/{old_id}").status_code == 404
    with factory() as db:
        claim_profiles(db, ALICE)
    assert alice.get("/api/v1/board", headers={HEADER: str(old_id)}).status_code == 200


def test_auto_sync_only_runs_for_the_owner(alice, bob, monkeypatch, settings_env):
    seen = []
    monkeypatch.setattr(main, "maybe_auto_sync", lambda tasks, profile, db: seen.append(profile.id) or [])
    mine, theirs = profile_header(alice), profile_header(bob)
    assert alice.get("/api/v1/board", headers=theirs).status_code == 404
    assert make_anonymous_status(alice, theirs) == 401
    assert seen == []
    assert alice.get("/api/v1/board", headers=mine).status_code == 200
    assert seen == [int(mine[HEADER])]


def make_anonymous_status(client, headers):
    saved = client.cookies.get(auth.SESSION_COOKIE)
    client.cookies.delete(auth.SESSION_COOKIE)
    try:
        return client.get("/api/v1/board", headers=headers).status_code
    finally:
        client.cookies.set(auth.SESSION_COOKIE, saved)


# --- CSRF and Host -----------------------------------------------------------------------------


def test_a_cross_origin_write_is_refused(alice):
    header = profile_header(alice)
    body = {"name": "Mine"}
    assert alice.post("/api/v1/profiles", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert alice.post("/api/v1/profiles", json=body, headers={"Origin": "null"}).status_code == 403
    assert alice.delete("/api/v1/profiles/1", headers={"Origin": "http://localhost.evil.example"}).status_code == 403
    assert alice.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert alice.get("/api/auth/me").status_code == 200  # the refused logout did nothing
    # Reads are not state-changing; no Origin (curl, the iOS app) and the site's own origins pass.
    assert alice.get("/api/v1/board", headers={**header, "Origin": "https://evil.example"}).status_code == 200
    assert alice.post("/api/v1/profiles", json={"name": "A"}).status_code == 201
    assert alice.post("/api/v1/profiles", json={"name": "B"}, headers={"Origin": "http://localhost"}).status_code == 201
    public = {"Origin": "http://localhost:8000"}  # GAMESTACK_PUBLIC_ORIGIN, for a proxy that rewrites Host
    assert alice.post("/api/v1/profiles", json={"name": "C"}, headers=public).status_code == 201


def test_the_origin_check_also_applies_without_sign_in(client):
    assert (
        client.post("/api/v1/profiles", json={"name": "X"}, headers={"Origin": "https://evil.example"}).status_code
        == 403
    )
    assert (
        client.post("/api/v1/profiles", json={"name": "X"}, headers={"Origin": "http://localhost"}).status_code == 201
    )


def test_a_request_for_another_host_name_is_refused(client, make_client):
    assert client.get("/api/v1/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/v1/health", headers={"Host": "rebind.example:8000"}).status_code == 400
    assert client.get("/api/v1/health", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/v1/health", headers={"Host": "[::1]:8000"}).status_code == 200
    assert client.get("/api/v1/health", headers={"Host": "localhost:5173"}).status_code == 200


def test_allowed_hosts_include_the_redirect_uri_and_public_origin():
    s = Settings(
        gamestack_allowed_hosts="localhost, [::1]",
        discord_redirect_uri="https://games.example.com/api/auth/callback",
        gamestack_public_origin="https://other.example.org",
    )
    assert auth.allowed_hosts(s) == ["localhost", "::1", "games.example.com", "other.example.org"]
    assert auth.trusted_origins(s) == {"https://games.example.com", "https://other.example.org"}
    assert (
        auth.redirect_uri(Settings(gamestack_public_origin="https://g.example/"))
        == "https://g.example/api/auth/callback"
    )


# --- startup refusals and modes ----------------------------------------------------------------


def settings(**values):
    base = {"gamestack_auth": "none"}
    return Settings(**{**base, **values})


def test_none_mode_is_only_allowed_on_loopback():
    validate_auth_config(settings())
    validate_auth_config(settings(gamestack_allowed_hosts="localhost,127.0.0.1,127.0.0.2,::1"))
    for hosts in ("localhost,games.example.com", "192.168.1.5", "*", "0.0.0.0"):
        with pytest.raises(ConfigError, match="loopback"):
            validate_auth_config(settings(gamestack_allowed_hosts=hosts))
    with pytest.raises(ConfigError, match="loopback"):  # the redirect URI's host counts too
        validate_auth_config(settings(discord_redirect_uri="https://games.example.com/api/auth/callback"))


def test_discord_mode_needs_its_configuration():
    complete = {
        "gamestack_auth": "discord",
        "discord_client_id": "i",
        "discord_client_secret": "s",
        "gamestack_public_origin": "https://games.example.com",
    }
    validate_auth_config(Settings(**complete))
    validate_auth_config(
        Settings(
            **{
                **complete,
                "gamestack_public_origin": "",
                "discord_redirect_uri": "http://localhost:5173/api/auth/callback",
            }
        )
    )
    for missing, text in (
        ("discord_client_id", "DISCORD_CLIENT_ID"),
        ("discord_client_secret", "DISCORD_CLIENT_SECRET"),
    ):
        with pytest.raises(ConfigError, match=text):
            validate_auth_config(Settings(**{**complete, missing: ""}))
    with pytest.raises(ConfigError, match="GAMESTACK_PUBLIC_ORIGIN"):
        validate_auth_config(Settings(**{**complete, "gamestack_public_origin": ""}))


def test_the_server_refuses_to_start_with_an_unsafe_configuration(settings_env, factory):
    settings_env(gamestack_auth="none", gamestack_allowed_hosts="localhost,games.example.com")
    with pytest.raises(ConfigError), TestClient(main.app, base_url="http://localhost"):
        pass
    settings_env(gamestack_auth="discord", discord_client_id="", discord_client_secret="")
    with pytest.raises(ConfigError), TestClient(main.app, base_url="http://localhost"):
        pass


def test_the_default_mode_is_discord():
    assert Settings.model_fields["gamestack_auth"].default == "discord"
    assert get_settings().gamestack_auth == "none"  # only because the test suite sets it


def test_none_mode_reports_it_and_has_no_sign_in(client):
    assert client.get("/api/auth/me").json() == {"auth": "none", "user": None}
    assert client.get("/api/auth/login").status_code == 404
    assert client.post("/api/auth/logout").status_code == 404
    assert client.get("/api/v1/profiles").status_code == 200
    # Everything is open, as before: unowned and owned profiles alike.
    pid = client.post("/api/v1/profiles", json={"name": "Open"}).json()["id"]
    assert client.get("/api/v1/board", headers={HEADER: str(pid)}).status_code == 200


# --- claiming existing profiles ----------------------------------------------------------------


def test_claim_profiles_assigns_unowned_profiles_and_creates_the_user(factory):
    with factory() as db:
        db.add_all([Profile(name="Me", name_key="me"), Profile(name="Sam", name_key="sam")])
        db.commit()
        user, claimed = claim_profiles(db, ALICE)
        assert sorted(p.name for p in claimed) == ["Me", "Sam"]
        assert (user.discord_id, user.username) == (ALICE, ALICE)
        assert {p.user_id for p in db.scalars(select(Profile))} == {user.id}
        assert claim_profiles(db, ALICE)[1] == []  # nothing left to claim


def test_claim_profiles_leaves_other_owners_alone_and_resolves_name_clashes(factory):
    with factory() as db:
        other = User(discord_id=BOB, username="bob", created_at=utcnow())
        mine = User(discord_id=ALICE, username="alice", created_at=utcnow())
        db.add_all([other, mine])
        db.flush()
        db.add_all(
            [
                Profile(name="Me", name_key="me", user_id=other.id),
                Profile(name="Me", name_key="me", user_id=mine.id),
                Profile(name="Me", name_key="me"),
            ]
        )
        db.commit()
        claim_profiles(db, ALICE)
        names = {(p.user_id, p.name) for p in db.scalars(select(Profile))}
        assert names == {(other.id, "Me"), (mine.id, "Me"), (mine.id, "Me (2)")}


def test_claim_profiles_rejects_a_bad_id(factory, capsys):
    with factory() as db, pytest.raises(ValueError, match="number"):
        claim_profiles(db, "not-an-id")
    from app.claim_profiles import main as claim_main

    assert claim_main(["nope"]) == 2
    assert claim_main([]) == 2


def test_the_access_log_never_shows_the_oauth_code_or_state():
    import logging

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/api/auth/callback?code=SECRETCODE&state=SECRETSTATE&x=1", "1.1", 302),
        None,
    )
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    text = record.getMessage()
    assert "SECRET" not in text and "x=1" in text and "code=<redacted>" in text
