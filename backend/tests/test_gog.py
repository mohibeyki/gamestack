import csv
import io
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import gog, library, matching
from app import igdb as igdb_module
from app.config import get_settings
from app.integrations import credentials_for, save_credentials
from app.models import BoardCard, GOGLibraryItem, IGDBGame, IntegrationCredential, utcnow
from app.security import decrypt_secret
from tests.fakes import CODE, LOGIN_TOKEN, gog_connect, gog_fake_igdb, gog_run_sync, product
from tests.helpers import new_profile
from tests.resume import assert_resumed_sync_equals_one_run


@pytest.fixture
def fake(fake_gog):
    return fake_gog


def expire_access(factory, pid):
    with factory() as db:
        creds = credentials_for(db, pid, "gog")
        creds["access_expires_at"] = (utcnow() - timedelta(minutes=5)).isoformat()
        save_credentials(db, pid, "gog", creds)


def test_parse_code_accepts_bare_code_and_whole_redirect_url():
    assert gog.parse_code(f"  {CODE}\n") == CODE
    url = f"https://embed.gog.com/on_login_success?origin=client&code={CODE}&state=x"
    assert gog.parse_code(url) == CODE
    assert gog.parse_code(f"code={CODE}") == CODE
    assert gog.parse_code(f'"{url}"') == CODE
    for bad in ["", "short", "https://embed.gog.com/on_login_success?origin=client", "not a code!" * 5]:
        with pytest.raises(ValueError, match="doesn't look like a GOG code"):
            gog.parse_code(bad)


GALAXY_LOGIN_URL = (
    "https://auth.gog.com/auth?client_id=46899977096215655"
    "&redirect_uri=https%3A%2F%2Fembed.gog.com%2Fon_login_success%3Forigin%3Dclient"
    "&response_type=code&layout=client2"
)


def test_login_url_is_served_by_the_backend_and_follows_the_endpoint_settings(client, monkeypatch):
    pid, h = new_profile(client)
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["login_url"] == GALAXY_LOGIN_URL
    monkeypatch.setattr(get_settings(), "gog_auth_url", "https://auth.example.test")
    monkeypatch.setattr(get_settings(), "gog_embed_url", "https://embed.example.test")
    url = client.get("/api/v1/integrations", headers=h).json()["gog"]["login_url"]
    assert url == (
        "https://auth.example.test/auth?client_id=46899977096215655"
        "&redirect_uri=https%3A%2F%2Fembed.example.test%2Fon_login_success%3Forigin%3Dclient"
        "&response_type=code&layout=client2"
    )


def test_connect_exchanges_a_code_or_url_and_stores_only_encrypted_tokens(client, factory, fake):
    pid, h = new_profile(client)
    url = f"https://embed.gog.com/on_login_success?origin=client&code={CODE}"
    body = gog_connect(client, h, url).json()
    assert body == {"configured": True, "username": "galaxy_fan"}
    method, endpoint, kw = fake.calls[0]
    assert (method, endpoint) == ("GET", "https://auth.gog.com/token")
    assert kw["params"] == {
        "client_id": "46899977096215655",
        "client_secret": gog.CLIENT_SECRET,
        "grant_type": "authorization_code",
        "code": CODE,
        "redirect_uri": "https://embed.gog.com/on_login_success?origin=client",
    }
    with factory() as db:
        row = db.get(IntegrationCredential, (pid, "gog"))
        assert CODE not in row.encrypted_payload and "access-1" not in row.encrypted_payload
        stored = json.loads(decrypt_secret(row.encrypted_payload))
    assert set(stored) == {"access_token", "access_expires_at", "refresh_token", "user_id", "username"}
    assert CODE not in json.dumps(stored) and stored["refresh_token"] == "refresh-1"
    status = client.get("/api/v1/integrations", headers=h)
    assert status.json()["gog"] == {
        "configured": True,
        "username": "galaxy_fan",
        "needs_reconnect": False,
        "login_url": GALAXY_LOGIN_URL,
    }
    for secret in ("access-1", "refresh-1", LOGIN_TOKEN, CODE, gog.CLIENT_SECRET, "me@example.com"):
        assert secret not in status.text and secret not in client.post("/api/v1/integrations/gog/test", headers=h).text
    assert client.get("/api/v1/integrations", headers=h).json()["psn"]["configured"] is False


def test_bad_code_is_a_400_and_a_rejected_one_is_a_502(client, fake):
    _, h = new_profile(client)
    bad = client.put("/api/v1/integrations/gog", json={"code": "nope"}, headers=h)
    assert bad.status_code == 400 and "GOG code" in bad.json()["detail"]
    fake.reject_code = True
    rejected = client.put("/api/v1/integrations/gog", json={"code": CODE}, headers=h)
    assert rejected.status_code == 502 and "rejected that code" in rejected.json()["detail"]
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["configured"] is False


def test_test_endpoint_and_disconnect(client, fake):
    _, h = new_profile(client)
    assert client.post("/api/v1/integrations/gog/test", headers=h).status_code == 409
    gog_connect(client, h)
    assert client.post("/api/v1/integrations/gog/test", headers=h).json() == {
        "connected": True,
        "username": "galaxy_fan",
    }
    assert client.delete("/api/v1/integrations/gog", headers=h).status_code == 204
    assert client.get("/api/v1/integrations", headers=h).json()["gog"] == {
        "configured": False,
        "username": None,
        "needs_reconnect": False,
        "login_url": GALAXY_LOGIN_URL,
    }
    assert client.post("/api/v1/sync/gog", headers=h).status_code == 409


def test_expired_access_token_is_refreshed_and_persisted(client, factory, fake):
    pid, h = new_profile(client)
    gog_connect(client, h)
    expire_access(factory, pid)
    assert client.post("/api/v1/integrations/gog/test", headers=h).status_code == 200
    refresh = [c for c in fake.calls if c[2].get("params", {}).get("grant_type") == "refresh_token"]
    assert len(refresh) == 1 and refresh[0][2]["params"]["refresh_token"] == "refresh-1"
    with factory() as db:
        creds = credentials_for(db, pid, "gog")
    assert creds["access_token"] == "access-2" and creds["refresh_token"] == "refresh-2"
    assert creds["username"] == "galaxy_fan" and creds["user_id"] == LOGIN_TOKEN

    client.post("/api/v1/integrations/gog/test", headers=h)
    assert len([c for c in fake.calls if c[2].get("params", {}).get("grant_type") == "refresh_token"]) == 1


def test_failed_refresh_asks_to_reconnect_and_stops_auto_sync(client, factory, fake):
    pid, h = new_profile(client)
    gog_connect(client, h)
    expire_access(factory, pid)
    fake.refresh_status = 400
    response = client.post("/api/v1/integrations/gog/test", headers=h)
    assert response.status_code == 502 and response.json()["detail"] == gog.EXPIRED
    assert client.get("/api/v1/integrations", headers=h).json()["gog"] == {
        "configured": False,
        "username": "galaxy_fan",
        "needs_reconnect": True,
        "login_url": GALAXY_LOGIN_URL,
    }
    assert client.post("/api/v1/sync/gog", headers=h).status_code == 409

    fake.refresh_status = 200
    gog_connect(client, h)
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is False


def test_sync_paginates_filters_non_games_and_matches_by_gog_id_then_title(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [
        product(101, "Alpha"),
        product(102, "Beta Deluxe Edition"),
        product(103, "Gamma Soundtrack", is_game=False),
        product(104, "Mystery Game"),
        product(105, "Delta"),
    ]
    searches: list[str] = []
    seen = gog_fake_igdb(monkeypatch, {"Beta": 2, "Delta": 4}, ids={"101": 1}, searches=searches)
    status, summary, error = gog_run_sync(client, factory, h)
    assert status == "completed", error
    pages = [c[2]["params"]["page"] for c in fake.calls if c[1].endswith("getFilteredProducts")]
    assert pages == [1, 2, 3]
    assert all(c[2]["headers"] == {"Authorization": "Bearer access-1"} for c in fake.calls[-3:])
    assert summary["gog_items"] == 5 and summary["matched_by_gog_id"] == 1 and summary["matched_by_title"] == 2
    assert summary["unmatched"] == 1 and summary["other_items"] == 1 and summary["removed"] == 0
    assert seen == [(["101", "102", "104", "105"], 5)]
    assert "Beta" in searches and "Gamma Soundtrack" not in searches
    with factory() as db:
        rows = {r.product_id: r for r in db.scalars(select(GOGLibraryItem))}
        assert rows["101"].igdb_id == 1 and rows["101"].match_method == "gog_id"
        assert rows["102"].igdb_id == 2 and rows["102"].match_method == "exact_title"
        assert rows["103"].app_type == "other" and rows["103"].igdb_id is None
        assert rows["104"].igdb_id is None and rows["104"].app_type == "game"
        assert rows["101"].image_url == "https://images.gog-statics.com/101_product_card_v2_thumbnail_271.jpg"
    board = client.get("/api/v1/board", headers=h).json()
    owned = next(c for c in board["columns"] if c["name"] == "Owned")
    assert sorted(card["igdb_id"] for card in owned["cards"]) == [1, 2, 4]
    assert {s["platform"] for card in owned["cards"] for s in card["stores"]} == {"GOG"}
    unmatched = client.get("/api/v1/sync/gog/unmatched", headers=h).json()["items"]
    assert [i["title"] for i in unmatched] == ["Mystery Game"]
    assert [i["title"] for i in client.get("/api/v1/sync/gog/items", headers=h).json()["items"]][0] == "Alpha"


def test_unmatched_can_be_matched_manually_or_hidden(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(7, "Obscure"), product(8, "Tool")]
    gog_fake_igdb(monkeypatch, {})
    gog_run_sync(client, factory, h)

    def igdb_game(db, igdb_id):
        game = IGDBGame(igdb_id=igdb_id, name="Obscure Game", raw_data={"game_type": 0})
        db.add(game)
        db.flush()
        return game

    monkeypatch.setattr(library, "add_game_by_id", igdb_game)
    assert client.post("/api/v1/sync/gog/items/7/match", json={"igdb_id": 70}, headers=h).json()["matched"] is True
    hidden = client.patch("/api/v1/sync/gog/items/8/classification", json={"app_type": "other"}, headers=h)
    assert hidden.json() == {"product_id": "8", "app_type": "other"}
    assert client.get("/api/v1/sync/gog/unmatched", headers=h).json()["items"] == []
    assert client.post("/api/v1/sync/gog/items/404/match", json={"igdb_id": 1}, headers=h).status_code == 404
    with factory() as db:
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 70)) is not None


def test_complete_response_removes_unowned_but_keeps_the_card(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta")]
    gog_fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    assert gog_run_sync(client, factory, h)[0] == "completed"
    fake.products = [product(1, "Alpha")]
    status, summary, _ = gog_run_sync(client, factory, h)
    assert status == "completed" and summary["removed"] == 1
    with factory() as db:
        assert [r.product_id for r in db.scalars(select(GOGLibraryItem))] == ["1"]
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 2)) is not None


@pytest.mark.parametrize("failure", ["http_error", "partial", "no_products"])
def test_failed_or_partial_sync_removes_nothing(client, factory, fake, monkeypatch, failure):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta")]
    gog_fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    assert gog_run_sync(client, factory, h)[0] == "completed"
    if failure == "http_error":
        fake.library_status = 500
    elif failure == "partial":
        fake.products = [product(1, "Alpha")]
        fake.reported_total = 2
    else:
        fake.products = []
        fake.reported_total = 2
    status, summary, error = gog_run_sync(client, factory, h)
    assert status == "failed" and error and summary["removed"] == 0
    with factory() as db:
        assert sorted(r.product_id for r in db.scalars(select(GOGLibraryItem))) == ["1", "2"]


def test_a_rejected_refresh_during_sync_fails_the_run_and_flags_reconnect(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha")]
    gog_fake_igdb(monkeypatch, {})
    expire_access(factory, pid)
    fake.refresh_status = 401
    status, _, error = gog_run_sync(client, factory, h)
    assert status == "failed" and error == gog.EXPIRED
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is True


def test_igdb_failure_keeps_the_row_for_a_retry(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha")]
    gog_fake_igdb(monkeypatch, {})

    def boom(*a, **k):
        raise gog.IGDBError("down")

    monkeypatch.setattr(igdb_module, "external_game_map", boom)
    monkeypatch.setattr(matching, "search_games", boom)
    status, summary, _ = gog_run_sync(client, factory, h)
    assert status == "completed" and summary["igdb_lookup_errors"] == 2 and summary["unmatched"] == 1


def test_secrets_never_leak_into_the_export(client, factory, fake, monkeypatch):
    a, ha = new_profile(client)
    gog_connect(client, ha)
    fake.products = [product(1, "Alpha")]
    gog_fake_igdb(monkeypatch, {"Alpha": 1})
    assert gog_run_sync(client, factory, ha)[0] == "completed"
    exported = client.get("/api/v1/export.json", headers=ha).text + client.get("/api/v1/export.csv", headers=ha).text
    for secret in ("access-1", "refresh-1", LOGIN_TOKEN, CODE, gog.CLIENT_SECRET, "me@example.com", "galaxy_fan"):
        assert secret not in exported


def test_detail_stats_and_export_include_gog(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta")]
    gog_fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    gog_run_sync(client, factory, h)
    detail = client.get("/api/v1/games/1", headers=h).json()
    assert detail["stores"] == [
        {
            "platform": "GOG",
            "app_id": "1",
            "title": "Alpha",
            "playtime_forever": None,
            "last_played_at": None,
            "image_url": "https://images.gog-statics.com/1_product_card_v2_thumbnail_271.jpg",
            "trophy_progress": None,
            "platinum": False,
            "perfect": False,
        }
    ]
    stats = client.get("/api/v1/stats", headers=h).json()
    assert stats["store_counts"] == {"steam": 0, "playstation": 0, "gog": 2, "nintendo": 0, "xbox": 0}
    assert stats["playtime"]["total_minutes"] == 0 and stats["playtime"]["played_games"] == 0
    document = client.get("/api/v1/export.json", headers=h).json()
    by_id = {g["igdb_id"]: g for g in document["games"]}
    assert by_id[1]["gog"] == [{"product_id": "1", "title": "Alpha"}]
    rows = list(csv.DictReader(io.StringIO(client.get("/api/v1/export.csv", headers=h).text)))
    assert {r["igdb_id"]: r["gog_product_id"] for r in rows} == {"1": "1", "2": "2"}


def test_resync_keeps_what_the_user_classified(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(8, "Tool"), product(9, "Soundtrack Disc", is_game=False)]
    gog_fake_igdb(monkeypatch, {})
    gog_run_sync(client, factory, h)
    assert (
        client.patch("/api/v1/sync/gog/items/8/classification", json={"app_type": "other"}, headers=h).status_code
        == 200
    )
    assert (
        client.patch("/api/v1/sync/gog/items/9/classification", json={"app_type": "game"}, headers=h).status_code == 200
    )
    assert gog_run_sync(client, factory, h)[0] == "completed"
    with factory() as db:
        assert db.get(GOGLibraryItem, (pid, "8")).app_type == "other"
        assert db.get(GOGLibraryItem, (pid, "9")).app_type == "game"
    assert [i["product_id"] for i in client.get("/api/v1/sync/gog/unmatched", headers=h).json()["items"]] == ["9"]


def test_a_rejected_library_request_fails_the_run(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha")]
    gog_fake_igdb(monkeypatch, {})
    fake.library_status = 401
    status, _, error = gog_run_sync(client, factory, h)
    assert status == "failed" and error == gog.EXPIRED


def test_a_transient_refresh_failure_does_not_flag_reconnect(client, factory, fake):
    pid, h = new_profile(client)
    gog_connect(client, h)
    expire_access(factory, pid)
    for status, error in ((500, "server_error"), (400, "temporarily_unavailable")):
        fake.refresh_status, fake.token_error = status, error
        response = client.post("/api/v1/integrations/gog/test", headers=h)
        assert response.status_code == 502 and response.json()["detail"] != gog.EXPIRED
        assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is False


@pytest.mark.parametrize("total", ["many", [1], {"n": 1}])
def test_a_garbled_total_is_a_clear_error_not_a_crash(client, factory, fake, monkeypatch, total):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha")]
    fake.reported_total = total
    gog_fake_igdb(monkeypatch, {})
    status, _, error = gog_run_sync(client, factory, h)
    assert status == "failed" and error == "GOG returned an unexpected owned games list"


def test_the_reported_total_is_stored_as_reported(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta"), product(3, "Gamma")]
    fake.reported_total = "3"
    gog_fake_igdb(monkeypatch, {})
    status, summary, _ = gog_run_sync(client, factory, h)
    assert status == "completed"
    assert summary["gog_reported_count"] == 3 and summary["gog_unique_count"] == 3


def test_a_sync_in_one_item_steps_equals_an_unlimited_sync(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    products = [
        product(101, "Alpha"),
        product(102, "Beta Deluxe Edition"),
        product(103, "Gamma Soundtrack", is_game=False),
        product(104, "Mystery Game"),
        product(105, "Delta"),
        product(106, "Epsilon"),
    ]
    gog_fake_igdb(monkeypatch, {"Beta": 2, "Delta": 4, "Epsilon": 6}, ids={"101": 1})

    def set_store(changed):
        fake.products = [item for item in products if not changed or item["id"] not in (104, 106)]

    assert_resumed_sync_equals_one_run(factory, "gog", pid, set_store, GOGLibraryItem)


def test_matching_stops_after_three_igdb_errors_in_a_row(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(i, f"Game {i}") for i in range(1, 9)]
    gog_fake_igdb(monkeypatch, {})
    searched = []

    def boom(db, title, *a, **k):
        searched.append(title)
        raise gog.IGDBError("down")

    monkeypatch.setattr(matching, "search_games", boom)
    status, summary, _ = gog_run_sync(client, factory, h)
    assert status == "completed" and len(searched) == 3 and summary["unmatched"] == 8
    assert summary["skipped_sources"] == [{"source": "matching", "error": "down"}]


def test_titles_igdb_rejects_do_not_stop_matching(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    gog_connect(client, h)
    fake.products = [product(i, f"Game {i}") for i in range(1, 6)]
    gog_fake_igdb(monkeypatch, {})
    searched = []

    def search(db, title, *a, **k):
        searched.append(title)
        if title in ("Game 1", "Game 2", "Game 3"):
            raise igdb_module.IGDBRejected("IGDB returned HTTP 400")
        return []

    monkeypatch.setattr(matching, "search_games", search)
    status, summary, _ = gog_run_sync(client, factory, h)
    assert status == "completed" and {"Game 4", "Game 5"} <= set(searched)
    assert summary["igdb_lookup_errors"] == 3 and summary["skipped_sources"] == []
