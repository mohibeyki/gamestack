"""Steam sign-in (OpenID 2.0), linking, invites, sign-up modes, admins, admin endpoints and the Steam connection prefill."""

import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import delete, select

from app import auth, main, ratelimit
from app.claim import ClaimError, claim
from app.claim import main as claim_main
from app.config import Settings
from app.integrations import credentials_for, save_credentials
from app.invites import _hash
from app.models import AuthSession, BoardColumn, DiscordAccount, Invite, Profile, SteamAccount, SyncRun, User, utcnow
from tests.helpers import ALICE, BOB, EVE, add_card, error_of, make_profile, profile_of, sign_in

STEAM_A, STEAM_B, STEAM_C = "76561198000000001", "76561198000000002", "76561198000000003"
STEAM_OPENID = "https://steamcommunity.com/openid/login"
SIGNED = "signed,op_endpoint,claimed_id,identity,return_to,response_nonce,assoc_handle"


class FakeSteam:
    """Stands in for steamcommunity.com (check_authentication) and the Steam Web API (GetPlayerSummaries)."""

    def __init__(self):
        self.valid = True
        self.checks = []
        self.api_requests = []
        self.players = {STEAM_A: {"personaname": "Gaby", "avatarfull": "https://avatars.steamstatic.com/a_full.jpg"}}
        self.nonce_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert str(request.url) == STEAM_OPENID
            self.checks.append({k: v[0] for k, v in parse_qs(request.content.decode()).items()})
            return httpx.Response(
                200, text=f"ns:http://specs.openid.net/auth/2.0\nis_valid:{str(self.valid).lower()}\n"
            )
        self.api_requests.append(dict(request.url.params))
        steam_id = request.url.params["steamids"]
        players = [{"steamid": steam_id, **self.players[steam_id]}] if steam_id in self.players else []
        return httpx.Response(200, json={"response": {"players": players}})

    def nonce(self, age=0):
        self.nonce_count += 1
        issued = datetime.now(timezone.utc) - timedelta(seconds=age)
        return issued.strftime("%Y-%m-%dT%H:%M:%SZ") + f"nonce{self.nonce_count}"


@pytest.fixture
def steam(discord, monkeypatch, settings_env):
    """Discord and Steam both mocked behind one transport; Steam sign-in works for STEAM_A and STEAM_B."""
    settings_env(gamestack_admins=f"discord:{ALICE}, steam:{STEAM_A}")
    fake = FakeSteam()

    def route(request):
        return (discord if request.url.host == "discord.com" else fake).handler(request)

    monkeypatch.setattr(auth, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(route)))
    return fake


def assertion(state, steam_id=STEAM_A, **override):
    """What Steam appends to the return URL, with fields replaced (or removed with None)."""
    params = {
        "state": state,
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "id_res",
        "openid.op_endpoint": STEAM_OPENID,
        "openid.claimed_id": f"https://steamcommunity.com/openid/id/{steam_id}",
        "openid.identity": f"https://steamcommunity.com/openid/id/{steam_id}",
        "openid.return_to": f"http://localhost:8000/api/auth/steam/callback?state={state}",
        "openid.response_nonce": "",
        "openid.assoc_handle": "1234567890",
        "openid.signed": SIGNED,
        "openid.sig": "c2ln",
    }
    params.update(override)
    return {k: v for k, v in params.items() if v is not None}


def steam_login_state(client, query=""):
    login = client.get(f"/api/auth/steam/login{query}")
    assert login.status_code == 302, login.text
    return_to = parse_qs(urlsplit(login.headers["location"]).query)["openid.return_to"][0]
    return parse_qs(urlsplit(return_to).query)["state"][0]


def sign_in_steam(client, steam, steam_id=STEAM_A, query="", **override):
    login = client.get(f"/api/auth/steam/login{query}")
    if not login.headers["location"].startswith(STEAM_OPENID):
        return login  # refused before Steam was asked (a bad invite, no session to link to)
    state = parse_qs(urlsplit(parse_qs(urlsplit(login.headers["location"]).query)["openid.return_to"][0]).query)[
        "state"
    ][0]
    override.setdefault("openid.response_nonce", steam.nonce())
    return client.get("/api/auth/steam/callback", params=assertion(state, steam_id, **override))


@pytest.fixture
def gaby(steam, make_client):
    client = make_client()
    assert sign_in_steam(client, steam).headers["location"] == "/"
    return client


@pytest.fixture
def invite_mode(settings_env):
    """Sign-up closed to everyone without an invite. Request it after the accounts a test needs already exist."""
    settings_env(gamestack_signup="invite")


def admin_invite(client, days=None):
    response = client.post("/api/admin/invites", json={} if days is None else {"days": days})
    assert response.status_code == 201, response.text
    return response.json()


# --- Steam OpenID ------------------------------------------------------------------------------


def test_steam_login_redirects_to_steam_with_the_state_bound_to_the_browser(steam, make_client):
    response = make_client().get("/api/auth/steam/login")
    assert response.status_code == 302
    url = urlsplit(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == STEAM_OPENID
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    state = parse_qs(urlsplit(query["openid.return_to"]).query)["state"][0]
    assert query["openid.mode"] == "checkid_setup" and query["openid.ns"] == "http://specs.openid.net/auth/2.0"
    assert query["openid.return_to"] == f"http://localhost:8000/api/auth/steam/callback?state={state}"
    assert query["openid.realm"] == "http://localhost:8000"
    identifier_select = "http://specs.openid.net/auth/2.0/identifier_select"
    assert query["openid.claimed_id"] == query["openid.identity"] == identifier_select
    cookie = response.headers["set-cookie"]
    assert f"{auth.OAUTH_COOKIE}={state}" in cookie and "HttpOnly" in cookie


def test_a_valid_steam_sign_in_creates_the_account_and_is_verified_with_steam(
    steam, make_client, factory, settings_env
):
    settings_env(steam_api_key="server-key")
    client = make_client()
    response = sign_in_steam(client, steam)
    assert response.status_code == 302 and response.headers["location"] == "/"
    check = steam.checks[0]
    assert check["openid.mode"] == "check_authentication" and check["openid.sig"] == "c2ln"
    assert check["openid.claimed_id"].endswith(STEAM_A) and check["openid.signed"] == SIGNED
    assert steam.api_requests == [{"key": "server-key", "steamids": STEAM_A}]
    with factory() as db:
        user = db.scalar(select(User))
        account = db.scalar(select(SteamAccount))
        assert (account.user_id, account.steam_id, account.persona_name) == (user.id, STEAM_A, "Gaby")
        assert account.avatar_url == "https://avatars.steamstatic.com/a_full.jpg"
        assert (user.display_name, user.avatar_url) == ("Gaby", account.avatar_url)
        assert [p.user_id for p in db.scalars(select(Profile))] == [user.id]
        assert db.scalars(select(DiscordAccount)).all() == []
    me = client.get("/api/auth/me").json()
    assert me["user"]["display_name"] == "Gaby" and me["user"]["providers"]["steam"]["id"] == STEAM_A
    assert me["user"]["is_admin"] is True  # STEAM_A is listed in GAMESTACK_ADMINS


def test_without_a_server_key_the_steam_id_is_the_name(gaby, steam, factory):
    assert steam.api_requests == []
    assert gaby.get("/api/auth/me").json()["user"]["display_name"] == STEAM_A


def test_a_failing_persona_lookup_falls_back_to_the_steam_id(steam, make_client, settings_env):
    settings_env(steam_api_key="server-key")
    steam.players = {}
    assert sign_in_steam(make_client(), steam).headers["location"] == "/"
    steam.players = {STEAM_B: {"personaname": "Bee", "avatarfull": "https://evil.example/x.jpg"}}
    client = make_client()
    sign_in_steam(client, steam, STEAM_B)
    me = client.get("/api/auth/me").json()
    assert me["user"]["display_name"] == "Bee" and me["user"]["avatar_url"] is None  # avatar host not in the CSP list


def test_steam_says_the_assertion_is_not_valid(steam, make_client, factory):
    steam.valid = False
    client = make_client()
    assert error_of(sign_in_steam(client, steam)) == "steam_error"
    assert client.get("/api/auth/me").status_code == 401
    with factory() as db:
        assert db.scalars(select(User)).all() == []


def test_forged_assertions_are_refused_before_steam_is_asked(steam, make_client):
    def attempt(**override):
        ratelimit.reset()  # a sign-in attempt per call; the limit is not what is tested here
        return error_of(sign_in_steam(make_client(), steam, **override))

    assert attempt(**{"openid.op_endpoint": "https://steamcommunity.com.evil.example/openid/login"}) == "steam_error"
    assert attempt(**{"openid.mode": "id_res2"}) == "steam_error"
    assert attempt(**{"openid.return_to": "http://localhost:8000/api/auth/steam/callback?state=other"}) == "steam_error"
    assert attempt(**{"openid.return_to": "http://evil.example/api/auth/steam/callback"}) == "steam_error"
    for claimed in (
        "https://steamcommunity.com/openid/id/1234",
        f"http://steamcommunity.com/openid/id/{STEAM_A}",
        f"https://steamcommunity.com.evil.example/openid/id/{STEAM_A}",
        f"https://steamcommunity.com/openid/id/{STEAM_A}1",
        f"https://steamcommunity.com/openid/id/{STEAM_A}/x",
        "",
    ):
        assert attempt(**{"openid.claimed_id": claimed, "openid.identity": claimed}) == "steam_error", claimed
    # identity must match claimed_id, and the fields that matter must be among the signed ones.
    assert attempt(**{"openid.identity": f"https://steamcommunity.com/openid/id/{STEAM_B}"}) == "steam_error"
    assert attempt(**{"openid.signed": "signed,assoc_handle"}) == "steam_error"
    assert attempt(**{"openid.response_nonce": steam.nonce(age=3600)}) == "steam_error"  # stale
    assert attempt(**{"openid.response_nonce": "not-a-time"}) == "steam_error"
    assert steam.checks == []  # none of these reached Steam


def test_a_replayed_nonce_is_refused(steam, make_client):
    nonce = steam.nonce()
    assert sign_in_steam(make_client(), steam, **{"openid.response_nonce": nonce}).headers["location"] == "/"
    replay = sign_in_steam(make_client(), steam, **{"openid.response_nonce": nonce})
    assert error_of(replay) == "steam_error"
    assert len(steam.checks) == 1
    assert sign_in_steam(make_client(), steam).headers["location"] == "/"  # a fresh nonce is fine


def test_the_steam_state_must_match_the_browsers_cookie_and_is_good_once(steam, make_client):
    client = make_client()
    state = steam_login_state(client)
    other = make_client()  # another browser: no cookie
    params = assertion(state, **{"openid.response_nonce": steam.nonce()})
    assert error_of(other.get("/api/auth/steam/callback", params=params)) == "state_mismatch"
    client.cookies.set(auth.OAUTH_COOKIE, "something-else", path="/api/auth")
    assert error_of(client.get("/api/auth/steam/callback", params=params)) == "state_mismatch"
    client.cookies.set(auth.OAUTH_COOKIE, state, path="/api/auth")  # the state was burnt by the failed attempt
    assert error_of(client.get("/api/auth/steam/callback", params=params)) == "state_mismatch"
    assert steam.checks == []


def test_a_discord_state_cannot_complete_a_steam_callback(steam, make_client, discord):
    client = make_client()
    state = parse_qs(urlsplit(client.get("/api/auth/discord/login").headers["location"]).query)["state"][0]
    params = assertion(state, **{"openid.response_nonce": steam.nonce()})
    assert error_of(client.get("/api/auth/steam/callback", params=params)) == "state_mismatch"


def test_cancelling_at_steam_is_a_denial(steam, make_client):
    client = make_client()
    state = steam_login_state(client)
    response = client.get("/api/auth/steam/callback", params={"state": state, "openid.mode": "cancel"})
    assert error_of(response) == "denied"


def test_open_sign_up_creates_an_account_for_any_steam_id(steam, make_client, factory):
    client = make_client()
    assert sign_in_steam(client, steam, STEAM_C).headers["location"] == "/"
    me = client.get("/api/auth/me").json()
    assert me["user"]["display_name"] == STEAM_C and me["user"]["is_admin"] is False
    with factory() as db:
        assert len(db.scalars(select(Profile)).all()) == 1  # one automatic profile


def test_the_discord_urls_are_under_discord_and_the_old_ones_are_gone(discord, make_client):
    client = make_client()
    assert client.get("/api/auth/discord/login").headers["location"].startswith("https://discord.com/oauth2/authorize")
    assert client.get("/api/auth/login").status_code in (404, 405)
    assert client.get("/api/auth/callback").status_code in (404, 405)


def test_the_default_discord_redirect_is_under_the_public_origin(discord):
    assert auth.redirect_uri(Settings(gamestack_public_origin="https://g.example/")) == (
        "https://g.example/api/auth/discord/callback"
    )


def test_providers_lists_what_is_configured(steam, make_client, settings_env):
    assert make_client().get("/api/auth/providers").json() == {
        "auth": "accounts",
        "providers": ["discord", "steam"],
        "signup": "open",
    }
    settings_env(discord_client_id="", discord_client_secret="")
    client = make_client()
    assert client.get("/api/auth/providers").json()["providers"] == ["steam"]
    assert client.get("/api/auth/discord/login").status_code == 404
    assert sign_in_steam(client, steam).headers["location"] == "/"


def test_providers_in_none_mode(client):
    assert client.get("/api/auth/providers").json() == {"auth": "none", "providers": []}
    assert client.get("/api/auth/steam/login").status_code == 404


# --- linking -----------------------------------------------------------------------------------


def link_steam(client, steam, steam_id=STEAM_B):
    return sign_in_steam(client, steam, steam_id, query="?link=1")


def test_a_signed_in_user_links_steam_and_both_methods_then_sign_in_to_one_account(alice, steam, make_client, factory):
    response = link_steam(alice, steam)
    assert response.status_code == 302 and response.headers["location"] == "/?linked=steam"
    providers = alice.get("/api/auth/me").json()["user"]["providers"]
    assert providers["steam"]["id"] == STEAM_B and providers["discord"]["id"] == ALICE
    other = make_client()  # signing in with Steam now lands in Alice's account
    assert sign_in_steam(other, steam, STEAM_B).headers["location"] == "/"
    assert other.get("/api/auth/me").json()["user"]["id"] == alice.get("/api/auth/me").json()["user"]["id"]
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_a_linked_identity_signs_in_when_sign_up_is_invite_only(alice, steam, make_client, invite_mode):
    link_steam(alice, steam, STEAM_C)
    other = make_client()
    assert sign_in_steam(other, steam, STEAM_C).headers["location"] == "/"
    assert other.get("/api/auth/me").json()["user"]["display_name"] == "Alice A"


def test_linking_needs_a_session(steam, make_client, factory):
    response = make_client().get("/api/auth/steam/login?link=1")
    assert error_of(response) == "sign_in_required"
    assert make_client().get("/api/auth/discord/login?link=1").headers["location"].startswith("/?auth_error=")
    with factory() as db:
        assert db.scalars(select(SteamAccount)).all() == []


def test_a_link_flow_only_completes_for_the_user_who_started_it(alice, bob, steam):
    state = steam_login_state(alice, "?link=1")
    alice.cookies.delete(auth.SESSION_COOKIE)
    alice.cookies.set(auth.SESSION_COOKIE, bob.cookies.get(auth.SESSION_COOKIE))  # now signed in as somebody else
    params = assertion(state, STEAM_B, **{"openid.response_nonce": steam.nonce()})
    assert error_of(alice.get("/api/auth/steam/callback", params=params)) == "sign_in_required"


def test_an_identity_that_belongs_to_another_user_is_refused_and_nothing_is_merged(alice, bob, steam, factory):
    assert link_steam(bob, steam, STEAM_B).headers["location"] == "/?linked=steam"
    assert error_of(link_steam(alice, steam, STEAM_B)) == "already_linked"
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 2
        owners = {a.steam_id: a.user_id for a in db.scalars(select(SteamAccount))}
        assert owners == {STEAM_B: db.scalar(select(DiscordAccount.user_id).where(DiscordAccount.discord_id == BOB))}


def test_linking_a_second_account_of_the_same_provider_is_refused(alice, discord, factory):
    discord.signing_in = EVE
    login = alice.get("/api/auth/discord/login?link=1")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    response = alice.get("/api/auth/discord/callback", params={"code": "c", "state": state})
    assert error_of(response) == "provider_linked"


def test_relinking_the_identity_you_already_have_just_refreshes_it(alice, steam):
    link_steam(alice, steam, STEAM_A)
    assert error_of(link_steam(alice, steam, STEAM_B)) == "provider_linked"
    assert alice.get("/api/auth/me").json()["user"]["providers"]["steam"]["id"] == STEAM_A
    assert link_steam(alice, steam, STEAM_A).headers["location"] == "/?linked=steam"


def test_unlinking(alice, steam, discord):
    link_steam(alice, steam)
    assert alice.delete("/api/auth/steam").status_code == 204
    assert alice.get("/api/auth/me").json()["user"]["providers"]["steam"] is None
    assert alice.delete("/api/auth/steam").status_code == 404  # nothing to remove
    assert alice.delete("/api/auth/nonsense").status_code == 404


def test_the_last_sign_in_method_cannot_be_removed(alice, steam):
    response = alice.delete("/api/auth/discord")
    assert response.status_code == 409 and "only sign-in method" in response.json()["detail"]
    link_steam(alice, steam)
    assert alice.delete("/api/auth/discord").status_code == 204
    assert alice.delete("/api/auth/steam").status_code == 409  # now Steam is the last one
    assert alice.get("/api/auth/me").json()["user"]["providers"]["steam"]["id"] == STEAM_B


def test_unlinking_needs_a_session_and_keeps_the_origin_check(alice, steam, make_client):
    link_steam(alice, steam)
    assert make_client().delete("/api/auth/steam").status_code == 401
    assert alice.delete("/api/auth/steam", headers={"Origin": "https://evil.example"}).status_code == 403
    assert alice.get("/api/auth/me").json()["user"]["providers"]["steam"] is not None
    assert alice.delete("/api/auth/steam", headers={"Origin": "http://localhost"}).status_code == 204


# --- the Steam connection ----------------------------------------------------------------------


def steam_creds(factory, client):
    with factory() as db:
        return credentials_for(db, profile_of(factory, client), "steam")


def test_the_linked_steam_account_and_the_server_key_make_the_steam_connection(
    steam, make_client, factory, settings_env
):
    settings_env(steam_api_key="server-key")
    client = make_client()
    sign_in_steam(client, steam)
    creds = steam_creds(factory, client)
    assert creds["steam_id"] == STEAM_A and creds["api_key"] == "server-key"
    status = client.get("/api/v1/integrations").json()["steam"]
    assert status["configured"] is True and status["linked"] is True


def test_linking_steam_is_all_the_user_does(alice, steam, factory, settings_env):
    settings_env(steam_api_key="server-key")
    assert steam_creds(factory, alice)["steam_id"] == ""
    link_steam(alice, steam, STEAM_B)
    assert steam_creds(factory, alice)["steam_id"] == STEAM_B


def test_a_stored_steam_id_and_key_are_ignored_in_accounts_mode(alice, steam, factory, settings_env):
    settings_env(steam_api_key="server-key")
    with factory() as db:
        save_credentials(db, profile_of(factory, alice), "steam", {"steam_id": STEAM_C, "api_key": "my-own-key"})
    link_steam(alice, steam, STEAM_B)
    creds = steam_creds(factory, alice)
    assert (creds["steam_id"], creds["api_key"]) == (STEAM_B, "server-key")


def test_the_steam_id_cannot_be_typed_in_accounts_mode(alice):
    response = alice.put("/api/v1/integrations/steam", json={"steam_id": STEAM_C})
    assert response.status_code == 409 and "Account page" in response.json()["detail"]


def test_unlinking_steam_disconnects_it(alice, steam, factory, settings_env):
    settings_env(steam_api_key="server-key")
    link_steam(alice, steam, STEAM_B)
    assert alice.delete("/api/auth/steam").status_code == 204
    assert alice.get("/api/v1/integrations").json()["steam"]["configured"] is False


def test_without_a_server_key_steam_is_linked_but_not_configured(alice, steam, factory):
    link_steam(alice, steam, STEAM_B)
    assert alice.get("/api/auth/me").json()["user"]["providers"]["steam"]["id"] == STEAM_B
    status = alice.get("/api/v1/integrations").json()
    assert status["steam"]["linked"] is True and status["steam"]["configured"] is False
    assert status["service"]["steam"]["configured"] is False


def test_open_sign_up_creates_accounts_with_either_provider(discord, steam, make_client, factory):
    for client, ident in ((make_client(), "discord"), (make_client(), "steam")):
        if ident == "discord":
            assert sign_in(client, discord, EVE).headers["location"] == "/"
        else:
            assert sign_in_steam(client, steam, STEAM_C).headers["location"] == "/"
        assert client.get("/api/auth/me").status_code == 200
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 2
        users = [u.id for u in db.scalars(select(User).order_by(User.id))]
        assert [p.user_id for p in db.scalars(select(Profile).order_by(Profile.id))] == users


def test_invite_mode_refuses_new_identities_without_an_invite(discord, steam, make_client, factory, settings_env):
    settings_env(gamestack_signup="invite")
    assert error_of(sign_in(make_client(), discord, EVE)) == "invite_required"
    assert error_of(sign_in_steam(make_client(), steam, STEAM_C)) == "invite_required"
    with factory() as db:
        assert db.scalars(select(User)).all() == []


def test_invite_mode_accepts_an_invite(alice, discord, steam, make_client, invite_mode):
    token = admin_invite(alice)["token"]
    newcomer = make_client()
    assert sign_in_steam(newcomer, steam, STEAM_C, query=f"?invite={token}").headers["location"] == "/"
    assert newcomer.get("/api/auth/me").status_code == 200


def test_existing_accounts_sign_in_under_invite_mode(alice, bob, discord, steam, make_client, invite_mode):
    link_steam(bob, steam, STEAM_C)
    assert sign_in(make_client(), discord, ALICE).headers["location"] == "/"
    assert sign_in_steam(make_client(), steam, STEAM_C).headers["location"] == "/"


def test_providers_reports_the_sign_up_mode(steam, make_client, settings_env):
    settings_env(gamestack_signup="invite")
    assert make_client().get("/api/auth/providers").json()["signup"] == "invite"


def test_admins_come_from_the_environment_for_both_providers(alice, bob, steam, make_client):
    assert alice.get("/api/auth/me").json()["user"]["is_admin"] is True
    assert bob.get("/api/auth/me").json()["user"]["is_admin"] is False
    gaby = make_client()
    sign_in_steam(gaby, steam, STEAM_A)
    assert gaby.get("/api/auth/me").json()["user"]["is_admin"] is True
    assert gaby.get("/api/admin/users").status_code == 200


def test_a_linked_identity_in_the_admin_list_makes_the_account_admin(bob, steam, settings_env):
    link_steam(bob, steam, STEAM_B)
    assert bob.get("/api/admin/users").status_code == 403
    settings_env(gamestack_admins=f"steam:{STEAM_B}")  # editing the env and restarting takes effect for old accounts
    assert bob.get("/api/auth/me").json()["user"]["is_admin"] is True
    assert bob.get("/api/admin/users").status_code == 200


def test_the_first_account_is_not_an_admin(discord, make_client, settings_env):
    settings_env(gamestack_admins="")
    client = make_client()
    sign_in(client, discord, EVE)
    assert client.get("/api/auth/me").json()["user"]["is_admin"] is False
    assert client.get("/api/admin/users").status_code == 403


def test_the_old_auth_alias_is_not_accepted():
    with pytest.raises(ValueError):
        Settings(gamestack_auth="discord")


def test_admin_entries_have_a_provider_prefix():
    s = Settings(gamestack_admins=f" discord:{ALICE} , steam:{STEAM_A},,")
    assert auth.admin_refs(s) == {("discord", ALICE), ("steam", STEAM_A)}
    assert auth.admin_refs(Settings()) == set()


@pytest.mark.parametrize("entry", [ALICE, "twitch:1", "steam:123", f"steam:{STEAM_A}x", "discord:abc", "discord:"])
def test_a_malformed_admin_entry_stops_the_server_starting(entry):
    s = Settings(gamestack_auth="accounts", gamestack_public_origin="https://g.example", gamestack_admins=entry)
    with pytest.raises(auth.ConfigError, match="GAMESTACK_ADMINS"):
        auth.validate_auth_config(s)


# --- invites -----------------------------------------------------------------------------------


def test_an_admin_creates_a_link_and_only_the_hash_is_stored(alice, factory):
    invite = admin_invite(alice)
    assert invite["url"] == f"http://localhost:8000/invite/{invite['token']}" and invite["status"] == "pending"
    with factory() as db:
        row = db.scalar(select(Invite))
        assert row.token_hash == _hash(invite["token"]) != invite["token"]
        assert row.created_by == db.scalar(select(User.id))
        assert (row.expires_at.replace(tzinfo=timezone.utc) - row.created_at.replace(tzinfo=timezone.utc)).days == 7
    listed = alice.get("/api/admin/invites").json()["invites"]
    assert [i["id"] for i in listed] == [invite["id"]] and "token" not in listed[0] and "url" not in listed[0]
    assert admin_invite(alice, days=1)["id"] != invite["id"]
    assert alice.post("/api/admin/invites", json={"days": 0}).status_code == 422
    assert alice.post("/api/admin/invites", json={"days": 400}).status_code == 422


def test_invite_endpoints_are_admin_only(alice, bob, make_client):
    invite = admin_invite(alice)
    assert bob.post("/api/admin/invites", json={}).status_code == 403
    assert bob.get("/api/admin/invites").status_code == 403
    assert bob.delete(f"/api/admin/invites/{invite['id']}").status_code == 403
    assert bob.delete("/api/admin/users/1").status_code == 403
    assert make_client().post("/api/admin/invites", json={}).status_code == 401
    assert alice.post("/api/admin/invites", json={}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_an_invite_creates_an_account_with_either_provider_once(alice, steam, make_client, factory, invite_mode):
    invite = admin_invite(alice)["token"]
    newcomer = make_client()
    response = sign_in_steam(newcomer, steam, STEAM_C, query=f"?invite={invite}")
    assert response.status_code == 302 and response.headers["location"] == "/"
    me = newcomer.get("/api/auth/me").json()
    assert me["user"]["display_name"] == STEAM_C and me["user"]["is_admin"] is False
    assert [i["status"] for i in alice.get("/api/admin/invites").json()["invites"]] == ["used"]
    with factory() as db:
        row = db.scalar(select(Invite))
        assert row.used_by == me["user"]["id"] and row.used_at is not None
    # Single use: a second person with the same link is refused, and so is the same link on the other provider.
    assert error_of(sign_in_steam(make_client(), steam, STEAM_B, query=f"?invite={invite}")) == "invite_invalid"


def test_an_invite_works_with_discord(alice, discord, make_client, invite_mode):
    invite = admin_invite(alice)["token"]
    client = make_client()
    discord.signing_in = EVE
    login = client.get(f"/api/auth/discord/login?invite={invite}")
    cookies = login.headers.get_list("set-cookie")
    invite_cookie = next(c for c in cookies if c.startswith(f"{auth.INVITE_COOKIE}="))
    assert invite in invite_cookie and "HttpOnly" in invite_cookie and "Path=/api/auth" in invite_cookie
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    assert invite not in login.headers["location"]
    done = client.get("/api/auth/discord/callback", params={"code": "c", "state": state})
    assert done.headers["location"] == "/"
    assert any(c.startswith(f"{auth.INVITE_COOKIE}=") and "Max-Age=0" in c for c in done.headers.get_list("set-cookie"))
    assert client.get("/api/auth/me").json()["user"]["display_name"] == "eve"
    discord.signing_in = ALICE
    assert error_of(client.get(f"/api/auth/discord/login?invite={invite}")) == "invite_invalid"


def test_a_bad_expired_or_revoked_invite_does_not_let_anyone_in(alice, steam, make_client, factory, invite_mode):
    assert error_of(make_client().get("/api/auth/steam/login?invite=nope")) == "invite_invalid"
    expired = admin_invite(alice)
    revoked = admin_invite(alice)
    with factory() as db:
        db.get(Invite, expired["id"]).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert (
        error_of(sign_in_steam(make_client(), steam, STEAM_C, query=f"?invite={expired['token']}")) == "invite_invalid"
    )
    assert alice.delete(f"/api/admin/invites/{revoked['id']}").status_code == 204
    assert (
        error_of(sign_in_steam(make_client(), steam, STEAM_C, query=f"?invite={revoked['token']}")) == "invite_invalid"
    )
    assert alice.delete(f"/api/admin/invites/{revoked['id']}").status_code == 404
    statuses = {i["id"]: i["status"] for i in alice.get("/api/admin/invites").json()["invites"]}
    assert statuses == {expired["id"]: "expired"}
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_an_invite_revoked_during_the_sign_in_is_refused_at_the_callback(
    alice, steam, make_client, factory, invite_mode
):
    invite = admin_invite(alice)
    client = make_client()
    state = steam_login_state(client, f"?invite={invite['token']}")
    assert alice.delete(f"/api/admin/invites/{invite['id']}").status_code == 204
    params = assertion(state, STEAM_C, **{"openid.response_nonce": steam.nonce()})
    assert error_of(client.get("/api/auth/steam/callback", params=params)) == "invite_invalid"
    with factory() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_an_invite_is_not_used_up_by_someone_who_already_has_an_account(alice, bob, discord, make_client, factory):
    invite = admin_invite(alice)["token"]
    client = make_client()
    state = parse_qs(urlsplit(client.get(f"/api/auth/discord/login?invite={invite}").headers["location"]).query)[
        "state"
    ][0]
    discord.signing_in = BOB
    assert client.get("/api/auth/discord/callback", params={"code": "c", "state": state}).headers["location"] == "/"
    with factory() as db:
        assert db.scalar(select(Invite)).used_at is None


def test_an_invite_cookie_from_an_earlier_attempt_is_not_reused(alice, steam, make_client):
    invite = admin_invite(alice)["token"]
    client = make_client()
    steam_login_state(client, f"?invite={invite}")
    assert client.cookies.get(auth.INVITE_COOKIE) == invite
    steam_login_state(client)  # a plain sign-in clears it
    assert client.cookies.get(auth.INVITE_COOKIE) is None


def test_the_invite_page_is_the_sign_in_screen_and_the_log_hides_tokens():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("1.2.3.4:5", "GET", "/invite/SECRETTOKEN", "1.1", 200),
        None,
    )
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    assert "SECRET" not in record.getMessage()
    record.args = (
        "1.2.3.4:5",
        "GET",
        "/api/auth/steam/callback?state=S1&openid.sig=SIG&openid.response_nonce=N&x=1",
        "1.1",
        302,
    )
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    text = record.getMessage()
    assert "S1" not in text and "SIG" not in text and "x=1" in text
    record.args = ("1.2.3.4:5", "GET", "/api/auth/steam/login?invite=TOK", "1.1", 302)
    assert all(f.filter(record) for f in logging.getLogger("uvicorn.access").filters)
    assert "TOK" not in record.getMessage()


# --- admin: users ------------------------------------------------------------------------------


def test_an_admin_deletes_an_account_and_what_it_owns(alice, bob, factory):
    bobs = bob.get("/api/auth/me").json()["user"]["id"]
    listed = alice.get("/api/admin/users").json()["users"]
    assert [(u["display_name"], u["is_admin"], u["providers"]) for u in listed] == [
        ("Alice A", True, ["discord"]),
        ("bob", False, ["discord"]),
    ]
    assert alice.delete(f"/api/admin/users/{bobs}").status_code == 204
    assert bob.get("/api/auth/me").status_code == 401  # their sessions went with them
    with factory() as db:
        assert db.get(User, bobs) is None
        assert [p.user_id for p in db.scalars(select(Profile))] == [db.scalar(select(User.id))]
        assert [a.discord_id for a in db.scalars(select(DiscordAccount))] == [ALICE]
        assert len(db.scalars(select(AuthSession)).all()) == 1
    assert alice.delete(f"/api/admin/users/{bobs}").status_code == 404


def test_an_admin_cannot_delete_themselves_and_deleting_keeps_used_invites_listed(
    alice, steam, make_client, invite_mode
):
    me = alice.get("/api/auth/me").json()["user"]["id"]
    assert alice.delete(f"/api/admin/users/{me}").status_code == 409
    token = admin_invite(alice)["token"]
    newcomer = make_client()
    sign_in_steam(newcomer, steam, STEAM_C, query=f"?invite={token}")
    their_id = newcomer.get("/api/auth/me").json()["user"]["id"]
    assert alice.delete(f"/api/admin/users/{their_id}").status_code == 204
    [invite] = alice.get("/api/admin/invites").json()["invites"]
    assert invite["status"] == "used" and invite["used_by"] is None  # still used, even though the account is gone
    assert error_of(sign_in_steam(make_client(), steam, STEAM_C, query=f"?invite={token}")) == "invite_invalid"


# --- claim ---------------------------------------------------------------------------------------


def unowned(db, games=0):
    profile, (column, _) = make_profile(db)
    for n in range(games):
        add_card(db, profile, column, 900 + profile.id * 10 + n, f"Game {n}")
    db.commit()
    return profile


def test_claim_takes_the_only_unowned_profile_and_creates_the_account(factory):
    with factory() as db:
        profile = unowned(db, games=2)
        user, claimed = claim(db, f"steam:{STEAM_A}")
        assert claimed.id == profile.id and claimed.user_id == user.id
        assert db.scalar(select(SteamAccount.user_id).where(SteamAccount.steam_id == STEAM_A)) == user.id


def test_a_bare_number_means_discord_and_an_empty_library_is_replaced(factory):
    with factory() as db:
        first = unowned(db)
        user, _ = claim(db, ALICE)
        assert db.scalar(select(DiscordAccount.user_id).where(DiscordAccount.discord_id == ALICE)) == user.id
        second = unowned(db)
        again, claimed = claim(db, f"discord:{ALICE}")  # the same account, not a new one
        assert again.id == user.id and claimed.id == second.id
        assert db.get(Profile, first.id) is None


def test_with_several_unowned_profiles_claim_lists_them_and_wants_an_id(factory):
    with factory() as db:
        first, second = unowned(db, games=3), unowned(db, games=1)
        with pytest.raises(ClaimError) as error:
            claim(db, ALICE)
        assert f"id {first.id}: 3 games" in str(error.value) and f"id {second.id}: 1 games" in str(error.value)
        assert db.scalar(select(DiscordAccount)) is None  # nothing was created
        _, claimed = claim(db, ALICE, second.id)
        assert claimed.id == second.id
        with pytest.raises(ClaimError, match="does not exist or already belongs"):
            claim(db, BOB, second.id)
        assert db.get(Profile, first.id).user_id is None


def test_claim_replaces_the_empty_profile_made_by_signing_in_first(alice, factory):
    with factory() as db:
        empty_id = profile_of(factory, alice)
        legacy = unowned(db, games=4)
        user, claimed = claim(db, f"discord:{ALICE}")
        assert claimed.id == legacy.id and claimed.user_id == user.id
        assert db.get(Profile, empty_id) is None
        assert db.scalars(select(Profile).where(Profile.user_id == user.id)).all() == [claimed]
    assert alice.get("/api/v1/board").json()["columns"][0]["name"] == "Backlog"


def test_claim_refuses_an_account_that_already_has_games(alice, factory):
    with factory() as db:
        mine = db.get(Profile, profile_of(factory, alice))
        column = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == mine.id))
        add_card(db, mine, column, 777, "Mine")
        legacy = unowned(db, games=1)
        db.commit()
        with pytest.raises(ClaimError, match="already has a library with games"):
            claim(db, f"discord:{ALICE}", legacy.id)
        assert db.get(Profile, legacy.id).user_id is None and db.get(Profile, mine.id) is not None


def test_claim_with_nothing_to_claim(factory):
    with factory() as db, pytest.raises(ClaimError, match="no unowned profile"):
        claim(db, ALICE)


@pytest.mark.parametrize("ref", ["steam:123", "steam:abc", "twitch:5", "steam:", "", "discord:x"])
def test_claim_rejects_malformed_references(factory, ref):
    with factory() as db, pytest.raises(ValueError, match="steam:"):
        claim(db, ref)


def test_claim_command_line(capsys):
    assert claim_main(["steam:12"]) == 2
    assert "error" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        claim_main(["a", "b"])


def test_every_account_has_a_linked_provider(discord, steam, make_client, factory):
    sign_in(make_client(), discord, EVE)
    sign_in_steam(make_client(), steam, STEAM_C)
    with factory() as db:
        for user in db.scalars(select(User)):
            linked = [p for p, v in auth.linked_providers(db, user).items() if v is not None]
            assert linked, user.display_name


# --- sync on sign-in ---------------------------------------------------------------------------------


@pytest.fixture
def started(factory, monkeypatch, settings_env):
    """Automatic syncing on, the server set up for IGDB and Steam; returns the ids of the queued runs."""
    settings_env(auto_sync_hours="24", igdb_client_id="id", igdb_client_secret="secret", steam_api_key="server-key")
    monkeypatch.setattr(main, "SessionLocal", factory)

    def queued_ids() -> list[int]:
        with factory() as db:
            return list(db.scalars(select(SyncRun.id).where(SyncRun.status == "queued")))

    return queued_ids


def connect_gog(factory, client, **extra):
    with factory() as db:
        save_credentials(db, profile_of(factory, client), "gog", {"refresh_token": "r", **extra})


def run_platforms(factory):
    from app.models import SyncRun

    with factory() as db:
        return [(run.platform, run.status) for run in db.scalars(select(SyncRun).order_by(SyncRun.id))]


def test_signing_in_with_discord_queues_the_connected_stores(alice, discord, make_client, factory, started):
    connect_gog(factory, alice)
    assert sign_in(make_client(), discord).headers["location"] == "/"
    assert run_platforms(factory) == [("gog", "queued")] and len(started()) == 1


def test_signing_in_again_soon_does_not_sync_what_was_just_synced(alice, discord, factory, started):
    connect_gog(factory, alice)
    sign_in(alice, discord)
    sign_in(alice, discord)
    assert run_platforms(factory) == [("gog", "queued")] and len(started()) == 1


def test_a_store_that_needs_reconnecting_is_not_synced_on_sign_in(alice, discord, make_client, factory, started):
    connect_gog(factory, alice, needs_reconnect=True)
    sign_in(make_client(), discord)
    assert run_platforms(factory) == [] and started() == []


def test_a_new_steam_account_syncs_steam_on_its_first_sign_in(steam, make_client, factory, started):
    assert sign_in_steam(make_client(), steam).headers["location"] == "/"
    assert run_platforms(factory) == [("steam", "queued")] and len(started()) == 1


def test_an_existing_steam_user_syncs_every_connected_store_when_signing_in_with_steam(
    alice, steam, make_client, factory, started
):
    connect_gog(factory, alice)
    link_steam(alice, steam, STEAM_A)
    with factory() as db:
        db.execute(delete(SyncRun))
        db.commit()
    assert sign_in_steam(make_client(), steam, STEAM_A).headers["location"] == "/"
    assert sorted(run_platforms(factory)) == [("gog", "queued"), ("steam", "queued")]


def test_nothing_syncs_on_sign_in_when_automatic_sync_is_off_or_igdb_is_missing(
    alice, discord, make_client, factory, started, settings_env
):
    connect_gog(factory, alice)
    settings_env(auto_sync_hours="0")
    sign_in(make_client(), discord)
    settings_env(auto_sync_hours="24", igdb_client_id="", igdb_client_secret="")
    sign_in(make_client(), discord)
    assert started() == []


def test_linking_an_account_syncs_the_due_stores(alice, steam, factory, started):
    connect_gog(factory, alice)
    link_steam(alice, steam, STEAM_B)
    assert sorted(run_platforms(factory)) == [("gog", "queued"), ("steam", "queued")]
