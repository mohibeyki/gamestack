"""IGDB and the Steam Web API key are server-wide settings; store connections are per user."""

import time

import httpx
import pytest

from app import igdb, service
from app.integrations import save_credentials
from app.models import IntegrationCredential, Profile
from app.security import encrypt_secret
from tests.helpers import expire_ephemeral_state


@pytest.fixture(autouse=True)
def _empty_token_cache():
    igdb._token_cache.clear()
    yield
    igdb._token_cache.clear()


@pytest.fixture
def twitch(monkeypatch, settings_env):
    """The server is set up for IGDB; Twitch hands out one token per request and IGDB answers every search."""
    settings_env(igdb_client_id="server-id", igdb_client_secret="server-secret")
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    seen = {"tokens": [], "queries": []}

    def post(url, **kwargs):
        request = httpx.Request("POST", url)
        if url == igdb.get_settings().twitch_token_url:
            assert kwargs["data"]["client_id"] == "server-id" and kwargs["data"]["client_secret"] == "server-secret"
            seen["tokens"].append(url)
            return httpx.Response(
                200, json={"access_token": f"token-{len(seen['tokens'])}", "expires_in": 3600}, request=request
            )
        assert kwargs["headers"]["Client-ID"] == "server-id"
        seen["queries"].append(kwargs["content"])
        return httpx.Response(200, json=[{"id": 7, "name": "Hades"}], request=request)

    monkeypatch.setattr(igdb.httpx, "post", post)
    return seen


def test_igdb_has_no_per_profile_credentials(factory):
    with factory() as db:
        profile = Profile()
        db.add(profile)
        db.flush()
        with pytest.raises(ValueError):
            save_credentials(db, profile.id, "igdb", {"client_id": "mine", "client_secret": "mine"})


def test_stored_igdb_credentials_from_an_old_version_are_ignored(factory, twitch):
    with factory() as db:
        profile = Profile()
        db.add(profile)
        db.flush()
        db.add(
            IntegrationCredential(
                profile_id=profile.id,
                platform="igdb",
                encrypted_payload=encrypt_secret('{"client_id": "old", "client_secret": "old"}'),
            )
        )
        db.commit()
        assert igdb.search_games(db, "hades")[0]["name"] == "Hades"


def test_the_igdb_credentials_cannot_be_saved_through_the_api(client):
    assert client.put("/api/v1/integrations/igdb", json={"client_id": "a", "client_secret": "b"}).status_code in (
        404,
        405,
    )
    assert client.post("/api/v1/integrations/igdb/test").status_code in (404, 405)
    assert "igdb" not in {name for name in client.get("/api/v1/integrations").json() if name != "service"}


def test_the_twitch_token_is_fetched_once_and_cached_until_it_nears_expiry(twitch):
    assert igdb._token() == ("server-id", "token-1")
    assert igdb._token() == ("server-id", "token-1")
    assert len(twitch["tokens"]) == 1
    igdb._token_cache["server-id"] = ("token-1", time.monotonic() - 1)
    expire_ephemeral_state()
    assert igdb._token() == ("server-id", "token-2")


def test_without_credentials_the_token_is_refused_before_any_request(settings_env):
    settings_env(igdb_client_id="", igdb_client_secret="")
    with pytest.raises(igdb.IGDBError, match="not configured"):
        igdb._token()


def test_two_users_search_with_the_one_server_configuration(alice, bob, twitch):
    for client in (alice, bob):
        response = client.get("/api/v1/igdb/search", params={"q": "hades"})
        assert response.status_code == 200 and response.json()["results"][0]["igdb_id"] == 7
    assert len(twitch["tokens"]) == 1


def test_an_admin_is_told_which_settings_to_set_and_other_users_that_search_is_not_set_up(alice, bob):
    admin = alice.get("/api/v1/integrations").json()["service"]["igdb"]
    other = bob.get("/api/v1/integrations").json()["service"]["igdb"]
    assert admin == {"configured": False, "message": "Set IGDB_CLIENT_ID and IGDB_CLIENT_SECRET in .env"}
    assert other == {"configured": False, "message": "Game search is not set up on this server yet"}
    assert service.IGDB_FOR_USER == "Game search is not set up on this server yet"
    searched = alice.get("/api/v1/igdb/search", params={"q": "hades"})
    assert searched.status_code == 503 and searched.json()["detail"] == admin["message"]
    assert bob.get("/api/v1/igdb/search", params={"q": "hades"}).json()["detail"] == other["message"]


def test_a_configured_server_has_no_service_message(alice, twitch, settings_env):
    settings_env(steam_api_key="server-key")
    status = alice.get("/api/v1/integrations").json()["service"]
    assert status["igdb"] == {"configured": True, "message": None}
    assert status["steam"] == {"configured": True, "message": None}


def test_the_steam_key_message_differs_for_an_admin_and_another_user(alice, bob):
    assert alice.get("/api/v1/integrations").json()["service"]["steam"]["message"] == "Set STEAM_API_KEY in .env"
    assert bob.get("/api/v1/integrations").json()["service"]["steam"]["message"] == service.STEAM_FOR_USER


def test_with_sign_in_off_the_owner_gets_the_setup_message(client):
    assert client.get("/api/v1/integrations").json()["service"]["igdb"]["message"] == service.IGDB_FOR_ADMIN


def test_with_sign_in_off_the_steam_id_is_typed_and_a_key_is_refused(client, settings_env):
    settings_env(steam_api_key="server-key")
    refused = client.put("/api/v1/integrations/steam", json={"api_key": "mine", "steam_id": "76561198000000000"})
    assert refused.status_code == 422
    saved = client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"})
    assert saved.status_code == 200
    status = client.get("/api/v1/integrations").json()["steam"]
    assert status["configured"] is True and status["linked"] is False


def test_a_second_instance_reads_the_token_from_the_table(twitch):
    assert igdb._token() == ("server-id", "token-1")
    igdb._token_cache.clear()
    assert igdb._token() == ("server-id", "token-1")
    assert len(twitch["tokens"]) == 1
