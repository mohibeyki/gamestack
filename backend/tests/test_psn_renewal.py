import threading
from datetime import timedelta

import pytest

from app import psn
from app.integrations import credentials_for, save_credentials
from app.models import utcnow
from app.util import parse_time, scrub_secrets
from tests.fakes import NPSSO, psn_connect
from tests.helpers import new_profile

SOON = timedelta(days=2)
PAST = -timedelta(days=1)


@pytest.fixture
def fake(fake_psn):
    return fake_psn


@pytest.fixture
def pid_and_headers(client, fake):
    pid, headers = new_profile(client)
    psn_connect(client, headers)
    fake.calls.clear()
    return pid, headers


@pytest.fixture
def connected(client, factory, pid_and_headers):
    pid, headers = pid_and_headers

    def age(refresh=SOON, access=timedelta(hours=1), **extra):
        with factory() as db:
            creds = credentials_for(db, pid, "psn")
            save_credentials(
                db,
                pid,
                "psn",
                {
                    **creds,
                    "access_expires_at": (utcnow() + access).isoformat(),
                    "refresh_expires_at": (utcnow() + refresh).isoformat(),
                    **extra,
                },
            )

    def stored():
        with factory() as db:
            return credentials_for(db, pid, "psn")

    def use():
        return client.post("/api/v1/integrations/psn/test", headers=headers)

    def status():
        return client.get("/api/v1/integrations", headers=headers).json()["psn"]

    return age, stored, use, status


def calls(fake):
    return [
        "exchange" if url.endswith("/oauth/authorize") else kw["data"]["grant_type"]
        for _, url, kw in fake.calls
        if "/oauth/" in url
    ]


EXCHANGE = ["exchange", "authorization_code"]


def test_a_connection_with_an_npsso_has_no_end_date_and_never_returns_it(client, connected):
    age, stored, use, status = connected
    assert stored()["npsso"] == NPSSO
    age(refresh=PAST, access=PAST)
    assert status() == {"configured": True, "online_id": "PlayerOne", "expires_at": None, "needs_reconnect": False}
    for path in ("/api/v1/integrations", "/api/auth/me", "/api/v1/export"):
        assert NPSSO not in client.get(path).text
    assert NPSSO not in scrub_secrets(f"Cookie: npsso={NPSSO}")


@pytest.mark.parametrize(("refresh", "access"), [(SOON, timedelta(hours=1)), (PAST, PAST), (-timedelta(days=30), PAST)])
def test_a_token_near_or_past_its_end_is_renewed_with_the_npsso(connected, fake, refresh, access):
    age, stored, use, _ = connected
    age(refresh=refresh, access=access)
    assert use().status_code == 200
    assert calls(fake) == EXCHANGE
    creds = stored()
    assert creds["npsso"] == NPSSO and creds["refresh_token"] == "refresh-2"
    assert parse_time(creds["refresh_expires_at"]) > utcnow() + timedelta(days=9)
    use()
    assert calls(fake) == EXCHANGE


def test_a_fresh_refresh_token_is_refreshed_not_renewed(connected, fake):
    age, _, use, _ = connected
    age(refresh=timedelta(days=5), access=PAST)
    assert use().status_code == 200
    assert calls(fake) == ["refresh_token"]


def test_an_invalid_refresh_token_is_replaced_with_the_npsso(connected, fake):
    age, stored, use, status = connected
    age(refresh=timedelta(days=5), access=PAST)
    fake.refresh_status = 400
    assert use().status_code == 200
    assert calls(fake) == ["refresh_token", *EXCHANGE]
    assert status()["needs_reconnect"] is False


def test_a_rejected_npsso_is_deleted_and_the_live_refresh_token_is_still_used(connected, fake):
    age, stored, use, status = connected
    age(access=PAST)
    fake.reject_npsso = True
    assert use().status_code == 200
    assert calls(fake) == ["exchange", "refresh_token"]
    assert "npsso" not in stored()
    assert status()["configured"] is True and status()["expires_at"]


@pytest.mark.parametrize("error", ["login_required", "interaction_required", "access_denied"])
@pytest.mark.parametrize("refresh", [PAST, timedelta(days=5)])
def test_a_rejected_npsso_and_a_dead_refresh_token_need_a_reconnect(connected, fake, refresh, error):
    age, stored, use, status = connected
    age(refresh=refresh, access=PAST)
    fake.authorize_error = error
    fake.refresh_status = 400
    response = use()
    assert response.status_code == 502 and response.json()["detail"] == psn.EXPIRED
    assert "npsso" not in stored()
    assert status()["needs_reconnect"] is True and status()["configured"] is False


@pytest.mark.parametrize(
    ("authorize", "code"), [(0, 200), (403, 200), (429, 200), (503, 200), (200, 200), (302, 401), (302, 503)]
)
def test_a_temporary_failure_keeps_everything_and_waits_before_the_next_try(connected, fake, authorize, code):
    age, stored, use, status = connected
    age()
    fake.authorize_status, fake.code_status = authorize, code
    assert use().status_code == 200
    attempted = calls(fake)
    assert attempted[0] == "exchange"
    assert use().status_code == 200
    assert calls(fake) == attempted
    assert stored()["npsso"] == NPSSO and stored()["refresh_token"] == "refresh-1"

    age(renew_after=(utcnow() - timedelta(minutes=1)).isoformat())
    fake.authorize_status, fake.code_status = 302, 200
    assert use().status_code == 200
    assert stored()["refresh_token"] == "refresh-2"


def test_a_temporary_failure_with_a_dead_refresh_token_stays_connected(connected, fake):
    age, stored, use, status = connected
    age(refresh=PAST, access=PAST)
    fake.authorize_status, fake.refresh_status = 503, 400
    response = use()
    assert response.status_code == 502 and "503" in response.json()["detail"]
    assert NPSSO not in response.text
    assert stored()["npsso"] == NPSSO
    assert status()["configured"] is True and status()["needs_reconnect"] is False


@pytest.mark.parametrize("error", ["temporarily_unavailable", "server_error"])
def test_a_temporary_authorize_error_keeps_the_npsso(connected, fake, error):
    age, stored, use, status = connected
    age(refresh=PAST, access=PAST)
    fake.authorize_error, fake.refresh_status = error, 400
    assert use().status_code == 502
    assert stored()["npsso"] == NPSSO
    assert status()["needs_reconnect"] is False


def test_parallel_requests_renew_once(connected, pid_and_headers, fake, factory):
    age, _, _, _ = connected
    age()
    pid = pid_and_headers[0]
    gate = threading.Barrier(4)
    tokens: list[str] = []

    def use():
        with factory() as db:
            credentials_for(db, pid, "psn")
            gate.wait()
            tokens.append(psn._access_token(db, pid))

    threads = [threading.Thread(target=use) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert calls(fake) == EXCHANGE
    assert tokens == ["access-2"] * 4


def test_a_connection_without_an_npsso_shows_its_date_and_needs_a_reconnect_when_it_ends(connected, fake):
    age, _, use, status = connected
    age(npsso=None)
    assert status()["expires_at"] and status()["configured"] is True
    assert use().status_code == 200 and calls(fake) == []
    age(refresh=PAST, access=PAST)
    assert status()["needs_reconnect"] is True
    assert use().status_code == 409 and calls(fake) == []


def test_disconnect_deletes_the_npsso(client, connected):
    _, stored, _, _ = connected
    assert client.delete("/api/v1/integrations/psn").status_code == 204
    assert stored() == {}


def test_a_refresh_that_returns_the_same_token_does_not_move_its_end(connected, fake, monkeypatch):
    age, stored, use, _ = connected
    age(refresh=timedelta(days=5), access=PAST)
    before = stored()["refresh_expires_at"]
    answer = {"access_token": "a", "expires_in": 3599, "refresh_token": "refresh-1", "refresh_token_expires_in": 863999}
    monkeypatch.setattr(psn, "_token_request", lambda data: answer)
    assert use().status_code == 200
    assert stored()["refresh_expires_at"] == before
