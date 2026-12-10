"""Discord sign-in, sessions, one library per account, self-service, the Origin and Host checks and the startup refusals."""

import hashlib
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import auth, main
from app.auth import ConfigError, validate_auth_config
from app.config import Settings, get_settings
from app.models import AuthSession, BoardCard, BoardColumn, DiscordAccount, IGDBGame, Profile, User, utcnow
from tests.helpers import ALICE, EVE, error_of, expire_ephemeral_state, profile_of, sign_in

# --- the sign-in flow --------------------------------------------------------------------------


def test_login_redirects_to_discord_with_state_and_pkce(discord, make_client):
    response = make_client().get("/api/auth/discord/login")
    assert response.status_code == 302
    url = urlsplit(response.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://discord.com/oauth2/authorize"
    assert query["client_id"] == "client-id"
    assert query["scope"] == "identify"
    assert query["redirect_uri"] == "http://localhost:8000/api/auth/discord/callback"
    assert query["code_challenge_method"] == "S256" and len(query["code_challenge"]) == 43
    assert "client-secret" not in response.headers["location"]
    cookie = response.headers["set-cookie"]
    assert f"{auth.OAUTH_COOKIE}={query['state']}" in cookie and "HttpOnly" in cookie and "Max-Age=600" in cookie


def test_an_allowed_account_signs_in_and_gets_a_hardened_session_cookie(discord, make_client, factory, settings_env):
    client = make_client()
    discord.signing_in = ALICE
    login = client.get("/api/auth/discord/login")
    settings_env(gamestack_cookie_secure="true")  # after the login, whose own cookie would then not be sent over http
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    response = client.get("/api/auth/discord/callback", params={"code": "the-code", "state": state})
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
        account = db.scalar(select(DiscordAccount))
        assert (account.user_id, account.discord_id, account.username, account.avatar) == (
            user.id,
            ALICE,
            "Alice A",
            "abc123",
        )
        assert (
            user.display_name == "Alice A"
            and user.avatar_url == f"https://cdn.discordapp.com/avatars/{ALICE}/abc123.png?size=64"
        )
        assert user.last_login_at is not None
        assert len(db.scalars(select(Profile).where(Profile.user_id == user.id)).all()) == 1


def test_me_reports_the_user_and_a_missing_session_is_401(alice, make_client):
    me = alice.get("/api/auth/me").json()
    avatar = f"https://cdn.discordapp.com/avatars/{ALICE}/abc123.png?size=64"
    assert me["auth"] == "accounts"
    assert me["signup"] == "open"
    user = me["user"]
    assert {k: user[k] for k in ("display_name", "avatar_url", "is_admin")} == {
        "display_name": "Alice A",
        "avatar_url": avatar,
        "is_admin": True,
    }
    assert user["providers"]["steam"] is None
    assert {k: user["providers"]["discord"][k] for k in ("id", "name", "avatar_url")} == {
        "id": ALICE,
        "name": "Alice A",
        "avatar_url": avatar,
    }
    anonymous = make_client().get("/api/auth/me")
    assert anonymous.status_code == 401 and anonymous.headers["x-gamestack-auth"] == "required"


def test_a_new_account_gets_one_profile_and_is_not_an_admin_unless_listed(discord, make_client, factory):
    client = make_client()
    assert sign_in(client, discord, EVE).headers["location"] == "/"
    assert client.get("/api/auth/me").json()["user"]["is_admin"] is False
    with factory() as db:
        assert [p.user_id for p in db.scalars(select(Profile))] == [db.scalar(select(User.id))]


def test_a_wrong_state_is_refused(discord, make_client, factory):
    client = make_client()
    assert error_of(sign_in(client, discord, state="forged")) == "state_mismatch"
    # No cookie at all (the callback was opened in another browser), and no prior login.
    assert (
        error_of(make_client().get("/api/auth/discord/callback", params={"code": "c", "state": "s"}))
        == "state_mismatch"
    )
    assert discord.token_requests == []
    with factory() as db:
        assert db.scalars(select(AuthSession)).all() == []


def test_a_state_works_once(discord, make_client):
    client = make_client()
    login = client.get("/api/auth/discord/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    first = client.get("/api/auth/discord/callback", params={"code": "c", "state": state})
    assert first.headers["location"] == "/"
    client.cookies.set(auth.OAUTH_COOKIE, state, path="/api/auth")
    assert error_of(client.get("/api/auth/discord/callback", params={"code": "c", "state": state})) == "state_mismatch"


def test_an_expired_sign_in_attempt_is_refused(discord, make_client):
    client = make_client()
    login = client.get("/api/auth/discord/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    expire_ephemeral_state()
    assert error_of(client.get("/api/auth/discord/callback", params={"code": "c", "state": state})) == "state_mismatch"


def test_discord_failures_and_denials_never_echo_upstream_text(discord, make_client):
    discord.token_status = 400
    response = sign_in(make_client(), discord)
    assert error_of(response) == "discord_error"
    assert "secret" not in response.headers["location"]
    client = make_client()
    login = client.get("/api/auth/discord/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    denied = client.get(
        "/api/auth/discord/callback", params={"error": "access_denied", "error_description": "x", "state": state}
    )
    assert error_of(denied) == "denied"


# --- sessions ----------------------------------------------------------------------------------


def test_the_api_needs_a_session_except_the_probes(discord, make_client):
    client = make_client()
    for path in ("/api/v1/board", "/api/v1/stats", "/api/v1/export.json", "/api/v1/nonsense"):
        response = client.get(path)
        assert response.status_code in (401, 404)
        if path != "/api/v1/nonsense":
            assert response.status_code == 401 and response.headers["x-gamestack-auth"] == "required", path
    assert client.post("/api/v1/sync/steam").status_code == 401
    assert client.get("/api/v1/health").json() == {"ok": True, "version": main.__version__}
    assert client.get("/api/v1/ready").status_code == 200


def test_every_route_is_behind_the_session_check():
    from fastapi.routing import APIRoute

    def has(dependant):
        return dependant.call is auth.require_login or any(has(d) for d in dependant.dependencies)

    unguarded = [r.path for r in main.app.routes if isinstance(r, APIRoute) and not has(r.dependant)]
    assert unguarded == []


def test_a_session_works_across_requests_and_logout_ends_it(alice, factory):
    assert alice.get("/api/v1/board").status_code == 200
    token = alice.cookies.get(auth.SESSION_COOKIE)
    logout = alice.post("/api/auth/logout")
    assert logout.status_code == 204
    assert "Max-Age=0" in logout.headers["set-cookie"]
    with factory() as db:
        assert db.scalars(select(AuthSession)).all() == []
    alice.cookies.set(auth.SESSION_COOKIE, token)  # a stolen copy of the cookie is dead too
    assert alice.get("/api/v1/board").status_code == 401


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


def test_signing_in_again_replaces_the_old_session_and_keeps_the_profiles(discord, make_client, factory):
    client = make_client()
    sign_in(client, discord)
    sign_in(client, discord)
    with factory() as db:
        assert len(db.scalars(select(AuthSession)).all()) == 1
        assert len(db.scalars(select(Profile)).all()) == 1


# --- ownership ---------------------------------------------------------------------------------


def test_each_account_has_its_own_library(alice, bob, factory):
    assert profile_of(factory, alice) != profile_of(factory, bob)
    with factory() as db:
        mine = db.get(Profile, profile_of(factory, alice))
        db.add(BoardColumn(profile_id=mine.id, name="Only Alice", position=99999))
        db.commit()
    assert "Only Alice" in [c["name"] for c in alice.get("/api/v1/board").json()["columns"]]
    assert "Only Alice" not in [c["name"] for c in bob.get("/api/v1/board").json()["columns"]]


def test_one_account_cannot_touch_anothers_cards(alice, bob, factory):
    with factory() as db:
        column = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == profile_of(factory, alice)))
        db.add(IGDBGame(igdb_id=5, name="Five", slug="five", raw_data={}))
        db.flush()
        card = BoardCard(profile_id=column.profile_id, igdb_id=5, column_id=column.id, position=1)
        db.add(card)
        db.commit()
        card_id = card.id
    assert bob.delete(f"/api/v1/cards/{card_id}").status_code == 404
    assert bob.post("/api/v1/cards/delete", json={"card_ids": [card_id]}).status_code == 404
    assert alice.delete(f"/api/v1/cards/{card_id}").status_code == 204


def test_an_unowned_profile_is_not_reachable_and_a_missing_profile_is_created(alice, factory):
    with factory() as db:
        old = Profile()
        db.add(old)
        db.commit()
        old_id = old.id
        db.delete(db.get(Profile, profile_of(factory, alice)))  # e.g. a library lost by hand
        db.commit()
    assert alice.get("/api/v1/board").status_code == 200  # a new empty one is made, not the unowned one
    assert profile_of(factory, alice) not in (None, old_id)
    with factory() as db:
        assert db.get(Profile, old_id).user_id is None


def test_auto_sync_only_runs_for_the_owner(alice, bob, monkeypatch, factory):
    seen = []
    monkeypatch.setattr(main, "maybe_auto_sync", lambda profile, db: seen.append(profile.id) or [])
    assert alice.get("/api/v1/board").status_code == 200
    assert seen == [profile_of(factory, alice)]


# --- self-service: /api/auth/me ----------------------------------------------------------------


def test_the_display_name_can_be_changed_and_is_cleaned(alice):
    response = alice.patch("/api/auth/me", json={"display_name": "  Al \x00 ice\x07  "})
    assert response.status_code == 200
    assert response.json()["user"]["display_name"] == "Al ice"
    assert response.json()["user"]["providers"]["discord"]["id"] == ALICE  # the same shape as GET
    assert alice.get("/api/auth/me").json()["user"]["display_name"] == "Al ice"
    for bad in ("", "x" * 101, " \x00 ", None):
        assert alice.patch("/api/auth/me", json={"display_name": bad}).status_code in (400, 422), bad


def test_renaming_needs_a_session(make_client, discord):
    assert make_client().patch("/api/auth/me", json={"display_name": "x"}).status_code == 401


def test_deleting_the_account_needs_the_name_and_removes_everything(alice, bob, factory):
    mine = profile_of(factory, alice)
    with factory() as db:
        db.add(BoardColumn(profile_id=mine, name="Extra", position=99999))
        db.commit()
    assert alice.request("DELETE", "/api/auth/me", json={"confirm": "wrong"}).status_code == 400
    assert alice.request("DELETE", "/api/auth/me").status_code == 422
    assert alice.get("/api/auth/me").status_code == 200
    response = alice.request("DELETE", "/api/auth/me", json={"confirm": "Alice A"})
    assert response.status_code == 204
    assert "Max-Age=0" in response.headers["set-cookie"]
    with factory() as db:
        assert db.scalar(select(DiscordAccount).where(DiscordAccount.discord_id == ALICE)) is None
        assert db.get(Profile, mine) is None
        assert db.scalars(select(BoardColumn).where(BoardColumn.profile_id == mine)).all() == []
        assert [u.display_name for u in db.scalars(select(User))] == ["bob"]
        assert len(db.scalars(select(AuthSession)).all()) == 1  # Bob's
    assert alice.get("/api/auth/me").status_code == 401
    assert bob.get("/api/v1/board").status_code == 200


def test_the_account_routes_do_not_exist_without_sign_in(client):
    assert client.patch("/api/auth/me", json={"display_name": "x"}).status_code == 404
    assert client.request("DELETE", "/api/auth/me", json={"confirm": "x"}).status_code == 404


# --- CSRF and Host -----------------------------------------------------------------------------


def test_a_cross_origin_write_is_refused(alice):
    body = {"display_name": "Mine"}
    assert alice.patch("/api/auth/me", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert alice.patch("/api/auth/me", json=body, headers={"Origin": "null"}).status_code == 403
    assert (
        alice.request(
            "DELETE", "/api/auth/me", json={"confirm": "Alice A"}, headers={"Origin": "http://localhost.evil.example"}
        ).status_code
        == 403
    )
    assert alice.post("/api/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert alice.get("/api/auth/me").json()["user"]["display_name"] == "Alice A"  # the refused writes did nothing
    # Reads are not state-changing; no Origin (curl, the iOS app) and the site's own origins pass.
    assert alice.get("/api/v1/board", headers={"Origin": "https://evil.example"}).status_code == 200
    assert alice.patch("/api/auth/me", json={"display_name": "A"}).status_code == 200
    assert (
        alice.patch("/api/auth/me", json={"display_name": "B"}, headers={"Origin": "http://localhost"}).status_code
        == 200
    )
    public = {"Origin": "http://localhost:8000"}  # GAMESTACK_PUBLIC_ORIGIN, for a proxy that rewrites Host
    assert alice.patch("/api/auth/me", json={"display_name": "C"}, headers=public).status_code == 200


def test_the_origin_check_also_applies_without_sign_in(client):
    body = {"goal_finished_per_year": 5, "goal_platinums_per_year": None}
    assert client.put("/api/v1/goals", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.put("/api/v1/goals", json=body, headers={"Origin": "http://localhost"}).status_code == 200


def test_a_request_for_another_host_name_is_refused(client, make_client):
    assert client.get("/api/v1/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/v1/health", headers={"Host": "rebind.example:8000"}).status_code == 400
    assert client.get("/api/v1/health", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/v1/health", headers={"Host": "[::1]:8000"}).status_code == 200
    assert client.get("/api/v1/health", headers={"Host": "localhost:5173"}).status_code == 200


def test_allowed_hosts_include_the_redirect_uri_and_public_origin():
    s = Settings(
        gamestack_allowed_hosts="localhost, [::1]",
        discord_redirect_uri="https://games.example.com/api/auth/discord/callback",
        gamestack_public_origin="https://other.example.org",
    )
    assert auth.allowed_hosts(s) == ["localhost", "::1", "games.example.com", "other.example.org"]
    assert auth.trusted_origins(s) == {"https://games.example.com", "https://other.example.org"}


# --- startup refusals and modes ----------------------------------------------------------------


def test_the_vercel_production_host_is_allowed_only_on_vercel():
    values = {"gamestack_public_origin": "https://games.example.com", "vercel_project_production_url": "app.vercel.app"}
    assert auth.allowed_hosts(Settings(serverless=True, **values))[-1] == "app.vercel.app"
    assert "app.vercel.app" not in auth.allowed_hosts(Settings(serverless=False, **values))
    own_origin = Settings(serverless=True, **{**values, "gamestack_public_origin": "https://app.vercel.app"})
    assert auth.allowed_hosts(own_origin).count("app.vercel.app") == 1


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
        validate_auth_config(settings(discord_redirect_uri="https://games.example.com/api/auth/discord/callback"))


def test_accounts_mode_needs_the_public_origin_and_a_complete_discord_pair():
    steam_only = {"gamestack_auth": "accounts", "gamestack_public_origin": "https://games.example.com"}
    validate_auth_config(Settings(**steam_only))  # Steam needs no secret, so this is a usable setup
    validate_auth_config(Settings(**steam_only, discord_client_id="i", discord_client_secret="s"))
    assert auth.enabled_providers(Settings(**steam_only)) == ["steam"]
    assert auth.enabled_providers(Settings(**steam_only, discord_client_id="i", discord_client_secret="s")) == [
        "discord",
        "steam",
    ]
    for lone in ({"discord_client_id": "i"}, {"discord_client_secret": "s"}):
        with pytest.raises(ConfigError, match="DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET"):
            validate_auth_config(Settings(**steam_only, **lone))
    for bad in ("", "games.example.com", "https://games.example.com/app"):
        with pytest.raises(ConfigError, match="GAMESTACK_PUBLIC_ORIGIN"):
            validate_auth_config(Settings(**{**steam_only, "gamestack_public_origin": bad}))
    with pytest.raises(ConfigError, match="GAMESTACK_PUBLIC_ORIGIN"):  # a redirect URI alone is no longer enough
        validate_auth_config(
            Settings(gamestack_auth="accounts", discord_redirect_uri="http://localhost/api/auth/discord/callback")
        )


def test_only_accounts_and_none_are_known_modes():
    assert Settings(gamestack_auth="none").gamestack_auth == "none"
    with pytest.raises(ValueError):
        Settings(gamestack_auth="discord")


def test_the_server_refuses_to_start_with_an_unsafe_configuration(settings_env, factory):
    settings_env(gamestack_auth="none", gamestack_allowed_hosts="localhost,games.example.com")
    with pytest.raises(ConfigError), TestClient(main.app, base_url="http://localhost"):
        pass
    settings_env(gamestack_auth="accounts", gamestack_public_origin="")
    with pytest.raises(ConfigError), TestClient(main.app, base_url="http://localhost"):
        pass


def test_the_default_mode_is_accounts():
    assert Settings.model_fields["gamestack_auth"].default == "accounts"
    assert get_settings().gamestack_auth == "none"  # only because the test suite sets it


def test_none_mode_reports_it_and_has_no_sign_in(client):
    assert client.get("/api/auth/me").json() == {"auth": "none", "user": None}
    assert client.get("/api/auth/discord/login").status_code == 404
    assert client.post("/api/auth/logout").status_code == 404
    assert client.get("/api/v1/board").status_code == 200  # open, on the lowest-id profile (made on first use)


def test_none_mode_uses_the_lowest_id_profile_and_creates_one_when_there_is_none(client, factory):
    with factory() as db:
        assert db.scalars(select(Profile)).all() == []
    assert client.get("/api/v1/board").status_code == 200
    with factory() as db:
        [first] = db.scalars(select(Profile)).all()
        assert first.user_id is None and db.scalars(select(BoardColumn)).all()
        db.add(Profile())
        db.commit()
    client.get("/api/v1/board")
    with factory() as db:
        assert len(db.scalars(select(Profile)).all()) == 2  # no third one was made
        db.add(BoardColumn(profile_id=first.id, name="Marker", position=99999))
        db.commit()
    assert "Marker" in [c["name"] for c in client.get("/api/v1/board").json()["columns"]]


def test_the_access_log_never_shows_the_oauth_code_or_state():
    import logging

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/api/auth/discord/callback?code=SECRETCODE&state=SECRETSTATE&x=1", "1.1", 302),
        None,
    )
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    text = record.getMessage()
    assert "SECRET" not in text and "x=1" in text and "code=<redacted>" in text
