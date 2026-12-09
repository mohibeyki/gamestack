from starlette.requests import Request

from app import ratelimit
from app.config import get_settings


def test_login_is_limited_with_retry_after(client):
    for _ in range(10):
        assert (
            client.get("/api/auth/discord/login", follow_redirects=False).status_code == 404
        )  # sign-in is off in tests
    blocked = client.get("/api/auth/discord/login", follow_redirects=False)
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= 60
    # the callback shares the group
    assert client.get("/api/auth/discord/callback", follow_redirects=False).status_code == 429


def test_store_actions_and_igdb_have_their_own_groups(client):
    for _ in range(10):
        client.post("/api/v1/integrations/steam/test")
    assert client.post("/api/v1/integrations/steam/test").status_code == 429
    assert client.put("/api/v1/integrations/gog", json={"code": "x"}).status_code == 429
    # IGDB search has its own, larger budget and the board is not limited at all
    assert client.get("/api/v1/igdb/search", params={"q": "zelda"}).status_code != 429
    assert client.get("/api/v1/board").status_code != 429


def test_fixed_window_resets_and_other_clients_are_independent():
    start = 1200.0
    assert [ratelimit.check("1.1.1.1", "g", 2, now=start + t) for t in (0, 1, 2)] == [0, 0, 58]
    assert ratelimit.check("2.2.2.2", "g", 2, now=start + 2) == 0
    assert ratelimit.check("1.1.1.1", "other", 2, now=start + 2) == 0
    assert ratelimit.check("1.1.1.1", "g", 2, now=start + 60) == 0  # the next window starts empty


def request_with(headers: dict[str, str], host: str = "10.0.0.1") -> Request:
    return Request(
        {"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()], "client": (host, 1)}
    )


def test_client_ip_headers_are_read_only_when_serverless(monkeypatch):
    request = request_with({"x-real-ip": "3.3.3.3", "x-forwarded-for": "4.4.4.4, 5.5.5.5"})
    assert ratelimit.client_ip(request) == "10.0.0.1"
    monkeypatch.setattr(get_settings(), "serverless", True)
    assert ratelimit.client_ip(request) == "3.3.3.3"
    assert ratelimit.client_ip(request_with({"x-forwarded-for": "4.4.4.4, 5.5.5.5"})) == "4.4.4.4"
    assert ratelimit.client_ip(request_with({})) == "10.0.0.1"
