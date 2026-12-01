"""Xbox as a sign-in method and a connected store: login state, linking, reconnect, unlink and the server setup."""

import sqlite3
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from app import auth, service
from app.auth import ConfigError, validate_auth_config
from app.config import Settings
from app.integrations import credentials_for
from app.models import IntegrationCredential, User, XboxAccount
from tests.fakes import GAMERTAG, XBOX_REDIRECT, XUID
from tests.helpers import alembic, error_of, profile_of, xbox_sign_in


def xbox_rows(factory):
    with factory() as db:
        return db.scalars(select(XboxAccount)).all()


def stored(factory, client):
    pid = profile_of(factory, client)
    with factory() as db:
        return credentials_for(db, pid, "xbox")


def test_login_goes_to_microsoft_with_the_xbox_scopes_and_a_state(xbox, make_client):
    response = make_client().get("/api/auth/xbox/login")
    assert response.status_code == 302
    url = urlsplit(response.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://login.live.com/oauth20_authorize.srf"
    assert query["client_id"] == "azure-id" and query["response_type"] == "code"
    assert query["scope"] == "Xboxlive.signin Xboxlive.offline_access"
    assert query["redirect_uri"] == XBOX_REDIRECT
    assert "azure-secret" not in response.headers["location"]
    assert query["code_challenge_method"] == "S256" and len(query["code_challenge"]) == 43
    assert f"{auth.OAUTH_COOKIE}={query['state']}" in response.headers["set-cookie"]


def test_a_new_account_signs_in_with_xbox_and_keeps_the_tokens(xbox, make_client, factory):
    client = make_client()
    response = xbox_sign_in(client)
    assert response.status_code == 302 and response.headers["location"] == "/"
    sent = xbox.calls[0][2]["data"]
    assert sent["code"] == "xbox-code-1111" and sent["redirect_uri"] == XBOX_REDIRECT
    assert sent["client_secret"] == "azure-secret-zzzz" and sent["grant_type"] == "authorization_code"
    me = client.get("/api/auth/me").json()["user"]
    assert me["display_name"] == GAMERTAG and me["is_admin"] is False
    assert me["providers"]["xbox"]["id"] == XUID and me["providers"]["xbox"]["name"] == GAMERTAG
    assert me["providers"]["discord"] is None
    with factory() as db:
        (account,) = db.scalars(select(XboxAccount)).all()
        assert (account.xuid, account.gamertag) == (XUID, GAMERTAG)
        assert "access-1" not in db.scalar(select(IntegrationCredential.encrypted_payload))
    creds = stored(factory, client)
    assert creds["refresh_token"] == "refresh-1" and creds["gamertag"] == GAMERTAG
    assert "refresh-1" not in client.get("/api/auth/me").text + client.get("/api/v1/integrations").text
    assert client.get("/api/v1/integrations").json()["xbox"] == {
        "configured": True,
        "gamertag": GAMERTAG,
        "needs_reconnect": False,
    }


def test_xbox_links_to_an_account_that_signed_in_another_way(xbox, alice, factory):
    assert xbox_sign_in(alice, "?link=true").headers["location"] == "/?linked=xbox"
    assert [r.xuid for r in xbox_rows(factory)] == [XUID]
    assert alice.get("/api/auth/me").json()["user"]["providers"]["xbox"]["id"] == XUID
    assert stored(factory, alice)["refresh_token"] == "refresh-1"


def test_linking_xbox_starts_the_store_sync(xbox, alice, monkeypatch):
    synced = []
    monkeypatch.setattr(auth, "after_sign_in", lambda user_id, linked=None: synced.append((user_id, linked)))
    xbox_sign_in(alice, "?link=true")
    assert synced == [(alice.get("/api/auth/me").json()["user"]["id"], "xbox")]


def test_an_xbox_account_of_another_user_is_refused_and_its_tokens_are_not_kept(xbox, alice, bob, factory):
    xbox_sign_in(alice, "?link=true")
    assert error_of(xbox_sign_in(bob, "?link=true")) == "already_linked"
    assert [r.user_id for r in xbox_rows(factory)] == [alice.get("/api/auth/me").json()["user"]["id"]]
    assert stored(factory, bob) == {}


def test_a_second_xbox_account_cannot_be_linked_to_the_same_user(xbox, alice):
    xbox_sign_in(alice, "?link=true")
    xbox.xuid = "2535400000000002"
    assert error_of(xbox_sign_in(alice, "?link=true")) == "provider_linked"


def test_signing_in_again_replaces_the_tokens_and_clears_a_reconnect_request(xbox, make_client, factory):
    first = make_client()
    xbox_sign_in(first)
    pid = profile_of(factory, first)
    with factory() as db:
        from app.integrations import merge_credentials

        merge_credentials(db, pid, "xbox", {"needs_reconnect": True})
    assert first.get("/api/v1/integrations").json()["xbox"]["needs_reconnect"] is True
    xbox_sign_in(make_client())
    assert stored(factory, first)["refresh_token"] == "refresh-2"
    assert first.get("/api/v1/integrations").json()["xbox"]["configured"] is True


def test_relinking_from_the_account_page_reconnects(xbox, alice, factory):
    xbox_sign_in(alice, "?link=true")
    pid = profile_of(factory, alice)
    with factory() as db:
        from app.integrations import merge_credentials

        merge_credentials(db, pid, "xbox", {"needs_reconnect": True})
    assert xbox_sign_in(alice, "?link=true").headers["location"] == "/?linked=xbox"
    status = alice.get("/api/v1/integrations").json()["xbox"]
    assert status["configured"] is True and status["needs_reconnect"] is False
    assert stored(factory, alice)["refresh_token"] == "refresh-2"


@pytest.mark.parametrize(
    "code, expected",
    [(2148916233, "xbox_no_profile"), (2148916238, "xbox_child_account"), (2148916999, "xbox_error")],
)
def test_xsts_errors_end_on_a_page_that_explains_them(xbox, make_client, factory, code, expected):
    xbox.xsts_error = code
    assert error_of(xbox_sign_in(make_client())) == expected
    assert xbox_rows(factory) == []


def test_the_code_is_exchanged_with_the_pkce_verifier(xbox, make_client):
    xbox_sign_in(make_client())
    exchange = next(kw for _, url, kw in xbox.calls if "oauth20_token" in url)
    assert exchange["data"]["code_verifier"]


def test_a_rejected_code_or_a_denied_login_creates_nothing(xbox, make_client, factory):
    xbox.token_error = (400, "invalid_grant")
    assert error_of(xbox_sign_in(make_client())) == "xbox_error"
    client = make_client()
    login = client.get("/api/auth/xbox/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    denied = client.get("/api/auth/xbox/callback", params={"error": "access_denied", "state": state})
    assert error_of(denied) == "denied"
    with factory() as db:
        assert db.scalars(select(User)).all() == [] and xbox_rows(factory) == []


def test_a_wrong_state_is_refused_before_any_request(xbox, make_client):
    assert error_of(xbox_sign_in(make_client(), state="forged")) == "state_mismatch"
    assert xbox.calls == []


def test_the_sign_in_is_offered_only_when_the_server_has_an_azure_app(discord, make_client, settings_env):
    assert "xbox" not in make_client().get("/api/auth/providers").json()["providers"]
    assert make_client().get("/api/auth/xbox/login").status_code == 404
    settings_env(xbox_client_id="azure-id", xbox_client_secret="azure-secret-zzzz")
    assert "xbox" in make_client().get("/api/auth/providers").json()["providers"]


def test_only_one_azure_setting_stops_the_server_starting():
    settings = Settings(
        gamestack_auth="accounts", gamestack_public_origin="http://localhost:8000", xbox_client_id="azure-id"
    )
    with pytest.raises(ConfigError, match="XBOX_CLIENT_SECRET"):
        validate_auth_config(settings)


def test_the_service_status_tells_admins_and_users_apart(discord, alice, bob):
    assert alice.get("/api/v1/integrations").json()["service"]["xbox"] == {
        "configured": False,
        "message": service.XBOX_FOR_ADMIN,
    }
    assert bob.get("/api/v1/integrations").json()["service"]["xbox"]["message"] == service.XBOX_FOR_USER


def test_the_service_status_is_clear_when_the_server_is_set_up(xbox, alice):
    assert alice.get("/api/v1/integrations").json()["service"]["xbox"] == {"configured": True, "message": None}


def test_unlinking_xbox_forgets_the_tokens_and_needs_another_sign_in_method(xbox, make_client, alice, factory):
    only = make_client()
    xbox_sign_in(only)
    assert only.delete("/api/auth/xbox").status_code == 409
    xbox.xuid = "2535400000000002"
    xbox_sign_in(alice, "?link=true")
    assert alice.delete("/api/auth/xbox").status_code == 204
    assert [row.xuid for row in xbox_rows(factory)] == [XUID]
    assert stored(factory, alice) == {}
    assert alice.get("/api/v1/integrations").json()["xbox"]["configured"] is False


def test_deleting_the_account_removes_the_xbox_link(xbox, alice, factory):
    xbox_sign_in(alice, "?link=true")
    display = alice.get("/api/auth/me").json()["user"]["display_name"]
    assert alice.request("DELETE", "/api/auth/me", json={"confirm": display}).status_code == 204
    assert xbox_rows(factory) == []


def test_the_migration_adds_the_tables_to_a_populated_database(tmp_path):
    db_file = tmp_path / "pop.db"
    alembic(db_file, "upgrade", "0032_service_credentials")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO users (id, display_name, created_at) VALUES (1, 'Me', '2026-01-01')")
    alembic(db_file, "upgrade", "head")
    insert = "INSERT INTO xbox_accounts (user_id, xuid, gamertag, linked_at) VALUES (?, ?, 'me', '2026-01-01')"
    with sqlite3.connect(db_file) as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(insert, (1, "9"))
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(insert, (1, "8"))
        con.execute("DELETE FROM users WHERE id = 1")
        assert con.execute("SELECT COUNT(*) FROM xbox_accounts").fetchone() == (0,)
        assert con.execute("SELECT COUNT(*) FROM xbox_library_items").fetchone() == (0,)
    alembic(db_file, "downgrade", "0032_service_credentials")
    with sqlite3.connect(db_file) as con:
        assert not {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'xbox%'")}
