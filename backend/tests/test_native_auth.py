"""Native app sign-in: the one-time code, bearer sessions, the link ticket and the redirects back to the app."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app import auth, ratelimit
from app.models import AuthSession, IntegrationCredential, XboxAccount, utcnow
from tests.fakes import XUID
from tests.helpers import ALICE, BOB, EVE, expire_ephemeral_state, xbox_sign_in


def native_sign_in(client, discord, discord_id=ALICE, params="", state=None):
    discord.signing_in = discord_id
    login = client.get("/api/auth/discord/login?native=1")
    assert login.status_code == 302
    sent = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    return client.get("/api/auth/discord/callback", params={"code": "the-code", "state": state or sent})


def app_query(response):
    assert response.status_code == 302
    url = urlsplit(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == auth.NATIVE_SCHEME
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def token(discord, make_client):
    client = make_client()
    code = app_query(native_sign_in(client, discord))["code"]
    return make_client().post("/api/auth/native/exchange", json={"code": code}).json()["token"]


def provider_query(login):
    return parse_qs(urlsplit(login.headers["location"]).query)


def test_native_logins_are_never_silent_and_web_logins_are_unchanged(discord, xbox, make_client):
    client = make_client()
    assert "gamestack_native" not in client.get("/api/auth/discord/login?native=1").headers["set-cookie"]
    assert provider_query(client.get("/api/auth/discord/login?native=1"))["prompt"] == ["consent"]
    assert provider_query(client.get("/api/auth/discord/login"))["prompt"] == ["none"]
    native_xbox = provider_query(client.get("/api/auth/xbox/login?native=1"))
    assert native_xbox["prompt"] == ["select_account"]
    assert "approval_prompt" not in native_xbox
    web_xbox = provider_query(client.get("/api/auth/xbox/login"))
    assert web_xbox["approval_prompt"] == ["auto"]
    assert "prompt" not in web_xbox


def test_the_access_log_hides_tickets_and_link_codes():
    text = "GET /x?ticket=abc&link_code=def&native=1 HTTP/1.1"
    assert auth._SECRET_QUERY.sub(r"\1<redacted>", text) == (
        "GET /x?ticket=<redacted>&link_code=<redacted>&native=1 HTTP/1.1"
    )


def test_a_native_sign_in_ends_at_the_app_with_a_code_and_no_session_cookie(discord, make_client, monkeypatch):
    synced = []
    monkeypatch.setattr(auth, "after_sign_in", lambda user_id, linked=None: synced.append((user_id, linked)))
    client = make_client()
    response = native_sign_in(client, discord)
    assert list(app_query(response)) == ["code"]
    assert not any(c.startswith(f"{auth.SESSION_COOKIE}=") for c in response.headers.get_list("set-cookie"))
    assert client.get("/api/auth/me").status_code == 401
    exchanged = make_client().post("/api/auth/native/exchange", json={"code": app_query(response)["code"]})
    assert exchanged.status_code == 200
    me = make_client().get("/api/auth/me", headers=bearer(exchanged.json()["token"]))
    assert me.json()["user"]["display_name"] == "Alice A"
    assert synced == [(me.json()["user"]["id"], None)]


@pytest.mark.parametrize(
    ("params", "expected"),
    [({"state": "wrong"}, "state_mismatch"), ({"error": "access_denied"}, "denied")],
)
def test_native_failures_go_back_to_the_app_with_the_web_codes(discord, make_client, params, expected):
    client = make_client()
    login = client.get("/api/auth/discord/login?native=1")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    response = client.get("/api/auth/discord/callback", params={"state": state, **params})
    assert app_query(response) == {"error": expected}


def test_native_provider_and_invite_errors_go_back_to_the_app(discord, make_client, settings_env):
    discord.token_status = 500
    assert app_query(native_sign_in(make_client(), discord)) == {"error": "discord_error"}
    discord.token_status = 200
    settings_env(gamestack_signup="invite")
    assert app_query(native_sign_in(make_client(), discord, EVE)) == {"error": "invite_required"}


def test_a_native_login_with_a_bad_invite_goes_back_to_the_app(discord, make_client, settings_env):
    settings_env(gamestack_signup="invite")
    response = make_client().get("/api/auth/discord/login?native=1&invite=nope")
    assert app_query(response) == {"error": "invite_invalid"}


def test_a_code_works_once(discord, make_client):
    code = app_query(native_sign_in(make_client(), discord))["code"]
    client = make_client()
    assert client.post("/api/auth/native/exchange", json={"code": code}).status_code == 200
    assert client.post("/api/auth/native/exchange", json={"code": code}).status_code == 400


def test_an_unknown_or_expired_code_is_refused(discord, make_client):
    client = make_client()
    assert client.post("/api/auth/native/exchange", json={"code": "made-up"}).status_code == 400
    code = app_query(native_sign_in(make_client(), discord))["code"]
    expire_ephemeral_state()
    assert client.post("/api/auth/native/exchange", json={"code": code}).status_code == 400


def test_a_bearer_token_authenticates_without_a_cookie_refresh(token, make_client, factory):
    with factory() as db:
        row = db.scalar(select(AuthSession))
        row.last_seen_at = utcnow() - timedelta(hours=2)
        db.commit()
    client = make_client()
    response = client.get("/api/v1/board", headers=bearer(token))
    assert response.status_code == 200
    assert "set-cookie" not in response.headers
    with factory() as db:
        assert db.scalar(select(AuthSession)).last_seen_at.replace(tzinfo=None) > (
            utcnow() - timedelta(minutes=1)
        ).replace(tzinfo=None)


def test_a_wrong_bearer_token_or_scheme_is_401(token, make_client):
    client = make_client()
    for headers in (bearer("nope"), {"Authorization": f"Basic {token}"}, {"Authorization": token}):
        response = client.get("/api/v1/board", headers=headers)
        assert response.status_code == 401 and response.headers[auth.AUTH_HEADER] == "required"


def test_bearer_logout_ends_the_session(token, make_client, factory):
    client = make_client()
    assert client.post("/api/auth/logout", headers=bearer(token)).status_code == 204
    with factory() as db:
        assert db.scalars(select(AuthSession)).all() == []
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 401


def test_bearer_requests_without_an_origin_pass_the_csrf_check_and_a_cross_site_origin_still_fails(token, make_client):
    client = make_client()
    assert (
        client.post("/api/auth/logout", headers={**bearer(token), "Origin": "https://evil.example"}).status_code == 403
    )
    assert client.post("/api/auth/logout", headers=bearer(token)).status_code == 204


def test_a_cookie_session_is_still_checked_when_a_bearer_header_rides_along(alice):
    response = alice.post("/api/auth/logout", headers={"Authorization": "Bearer x", "Origin": "https://evil.example"})
    assert response.status_code == 403


def test_link_start_needs_a_session_and_the_ticket_is_not_a_login_code(token, make_client):
    client = make_client()
    assert client.post("/api/auth/link/start").status_code == 401
    ticket = client.post("/api/auth/link/start", headers=bearer(token)).json()["ticket"]
    assert client.post("/api/auth/native/exchange", json={"code": ticket}).status_code == 400


def start_link(client, token, query="&native=1", ticket=None):
    ticket = ticket or client.post("/api/auth/link/start", headers=bearer(token)).json()["ticket"]
    return f"?link=1{query}&ticket={ticket}"


def finish(client, code, token):
    return client.post("/api/auth/link/finish", json={"code": code}, headers=bearer(token))


def link_code_of(client, token, **kwargs):
    return app_query(xbox_sign_in(client, start_link(client, token), **kwargs))["link_code"]


def xbox_accounts(factory):
    with factory() as db:
        return db.scalars(select(XboxAccount)).all()


def test_the_app_links_an_account_at_finish_and_the_stores_sync(xbox, token, make_client, factory, monkeypatch):
    synced = []
    monkeypatch.setattr(auth, "after_sign_in", lambda user_id, linked=None: synced.append((user_id, linked)))
    client = make_client()
    code = link_code_of(client, token)
    assert xbox_accounts(factory) == []
    assert synced == []
    response = finish(client, code, token)
    assert (response.status_code, response.json()) == (200, {"linked": "xbox"})
    me = client.get("/api/auth/me", headers=bearer(token)).json()["user"]
    assert me["providers"]["xbox"]["id"] == XUID
    assert [a.user_id for a in xbox_accounts(factory)] == [me["id"]]
    assert synced == [(me["id"], "xbox")]
    assert finish(client, code, token).status_code == 400


def test_the_callback_keeps_no_tokens_until_finish(xbox, token, make_client, factory):
    client = make_client()
    code = link_code_of(client, token)
    with factory() as db:
        assert db.scalars(select(IntegrationCredential)).all() == []
    finish(client, code, token)
    with factory() as db:
        assert len(db.scalars(select(IntegrationCredential)).all()) == 1


def test_a_ticket_minted_by_someone_else_cannot_link_the_victims_identity(xbox, discord, token, make_client, factory):
    attacker_ticket_query = start_link(make_client(), token)
    victim_token = (
        make_client()
        .post(
            "/api/auth/native/exchange", json={"code": app_query(native_sign_in(make_client(), discord, BOB))["code"]}
        )
        .json()["token"]
    )
    victim = make_client()
    code = app_query(xbox_sign_in(victim, attacker_ticket_query))["link_code"]
    assert xbox_accounts(factory) == []
    assert finish(victim, code, victim_token).status_code == 403
    assert xbox_accounts(factory) == []
    ratelimit.reset()
    assert finish(make_client(), code, token).status_code == 400


def test_finish_needs_the_user_the_link_was_started_for(xbox, discord, token, make_client, factory):
    client = make_client()
    code = link_code_of(client, token)
    assert client.post("/api/auth/link/finish", json={"code": code}).status_code == 401
    assert finish(client, "nope", token).status_code == 400
    assert xbox_accounts(factory) == []
    assert finish(client, code, token).status_code == 200


def test_an_expired_link_code_is_refused(xbox, token, make_client, factory):
    client = make_client()
    code = link_code_of(client, token)
    expire_ephemeral_state()
    assert finish(client, code, token).status_code == 400
    assert xbox_accounts(factory) == []


def test_a_link_code_is_not_a_login_code_or_a_ticket(xbox, token, make_client):
    client = make_client()
    code = link_code_of(client, token)
    assert client.post("/api/auth/native/exchange", json={"code": code}).status_code == 400
    assert app_query(link_login(client, f"?link=1&native=1&ticket={code}")) == {"error": "sign_in_required"}


def link_login(client, query):
    return client.get(f"/api/auth/xbox/login{query}")


def test_a_bad_reused_or_missing_ticket_goes_back_to_the_app(xbox, token, make_client):
    client = make_client()
    assert app_query(link_login(client, start_link(client, token, ticket="bad"))) == {"error": "sign_in_required"}
    query = start_link(client, token)
    assert "link_code" in app_query(xbox_sign_in(client, query))
    assert app_query(link_login(make_client(), query)) == {"error": "sign_in_required"}
    assert app_query(link_login(client, "?link=1&native=1")) == {"error": "sign_in_required"}


def test_an_expired_ticket_is_refused(xbox, token, make_client):
    client = make_client()
    query = start_link(client, token)
    expire_ephemeral_state()
    assert app_query(link_login(client, query)) == {"error": "sign_in_required"}


def test_a_ticket_does_not_start_a_web_link_flow(xbox, token, make_client):
    client = make_client()
    response = link_login(client, start_link(client, token, query=""))
    assert response.headers["location"] == "/?auth_error=sign_in_required"


def test_a_linking_failure_is_a_reason_code_at_finish(xbox, token, discord, make_client, factory):
    code = app_query(native_sign_in(make_client(), discord, BOB))["code"]
    bob_token = make_client().post("/api/auth/native/exchange", json={"code": code}).json()["token"]
    client = make_client()
    assert finish(client, link_code_of(client, token), token).status_code == 200
    ratelimit.reset()
    taken = finish(client, link_code_of(client, bob_token), bob_token)
    assert (taken.status_code, taken.json()["detail"]) == (409, "already_linked")


def test_the_exchange_is_rate_limited(discord, make_client):
    client = make_client()
    codes = [client.post("/api/auth/native/exchange", json={"code": "x"}).status_code for _ in range(11)]
    assert codes[-1] == 429


def test_the_native_flow_needs_no_state_in_the_process(discord, make_client):
    code = app_query(native_sign_in(make_client(), discord))["code"]
    assert make_client().post("/api/auth/native/exchange", json={"code": code}).status_code == 200
