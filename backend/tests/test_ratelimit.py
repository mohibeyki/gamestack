from app import ratelimit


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


def test_window_slides_and_other_clients_are_independent():
    assert [ratelimit.check("1.1.1.1", "g", 2, now=t) for t in (0, 1, 2)] == [0, 0, 60 - 0 - 2]
    assert ratelimit.check("2.2.2.2", "g", 2, now=2) == 0
    assert ratelimit.check("1.1.1.1", "other", 2, now=2) == 0
    assert ratelimit.check("1.1.1.1", "g", 2, now=60.5) == 0  # the first hit has left the window


def test_buckets_are_pruned(monkeypatch):
    for i in range(50):
        ratelimit.check(f"10.0.0.{i}", "g", 5, now=0)
    assert len(ratelimit._hits) == 50
    ratelimit.check("9.9.9.9", "g", 5, now=1000)
    assert list(ratelimit._hits) == [("9.9.9.9", "g")]
    monkeypatch.setattr(ratelimit, "_MAX_BUCKETS", 20)
    for i in range(100):
        ratelimit.check(f"10.1.0.{i}", "g", 5, now=1000 + i * 0.001)
    assert len(ratelimit._hits) <= 20
