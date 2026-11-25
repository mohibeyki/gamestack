"""GOG: code/URL sign-in, token refresh and reconnect, paginated library sync, matching, isolation and secrets."""

import csv
import io
import json
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import gog, main, matching
from app import igdb as igdb_module
from app.config import get_settings
from app.database import Base, get_db
from app.integrations import credentials_for, save_credentials
from app.models import BoardCard, GOGLibraryItem, IGDBGame, IntegrationCredential, SyncRun, utcnow
from app.security import decrypt_secret
from tests.test_stats import add_card, make_profile

BACKEND = Path(__file__).resolve().parents[1]
HEADER = "X-Gamestack-Profile"
CODE = "AbCd-123_xyz" * 6
LOGIN_TOKEN = "gog-user-id-9999"


@pytest.fixture
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def client(factory):
    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


class FakeGOG:
    """Stands in for httpx.request; records calls and answers by URL."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.products: list[dict] = []
        self.page_size = 2
        self.reject_code = False
        self.refresh_status = 200
        self.library_status = 200
        self.reported_total: int | None = None
        self.token_n = 0
        self.token_error = "invalid_grant"

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        req = httpx.Request(method, url)
        if url.endswith("/token"):
            grant = kw["params"]["grant_type"]
            if (grant == "authorization_code" and self.reject_code) or (
                grant == "refresh_token" and self.refresh_status != 200
            ):
                status = self.refresh_status if grant == "refresh_token" else 400
                return httpx.Response(status, json={"error": self.token_error}, request=req)
            self.token_n += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{self.token_n}",
                    "expires_in": 3600,
                    "refresh_token": f"refresh-{self.token_n}",
                    "user_id": LOGIN_TOKEN,
                },
                request=req,
            )
        if url.endswith("/userData.json"):
            return httpx.Response(200, json={"username": "galaxy_fan", "email": "me@example.com"}, request=req)
        if url.endswith("/account/getFilteredProducts"):
            if self.library_status != 200:
                return httpx.Response(self.library_status, request=req)
            page = kw["params"]["page"]
            size = self.page_size
            pages = max(1, -(-len(self.products) // size))
            total = len(self.products) if self.reported_total is None else self.reported_total
            return httpx.Response(
                200,
                json={
                    "page": page,
                    "totalPages": pages,
                    "totalProducts": total,
                    "products": self.products[(page - 1) * size : page * size],
                },
                request=req,
            )
        raise AssertionError(f"unexpected request {url}")


@pytest.fixture
def fake(monkeypatch):
    f = FakeGOG()
    monkeypatch.setattr(gog.httpx, "request", f)
    return f


@pytest.fixture(autouse=True)
def no_background(monkeypatch):
    monkeypatch.setattr(main, "_run_sync_task", lambda run_id: None)


def product(pid, title, is_game=True, **extra):
    return {
        "id": pid,
        "title": title,
        "slug": title.lower().replace(" ", "_"),
        "isGame": is_game,
        "image": f"//images/{pid}",
        **extra,
    }


def new_profile(client, name="Alice"):
    response = client.post("/api/v1/profiles", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"], {HEADER: str(response.json()["id"])}


def connect(client, headers, code=CODE):
    response = client.put("/api/v1/integrations/gog", json={"code": code}, headers=headers)
    assert response.status_code == 200, response.text
    return response


def fake_igdb(monkeypatch, games: dict[str, int], *, ids: dict[str, int] | None = None, searches=None):
    """Title search returns `games` (name -> igdb_id); the GOG id lookup returns `ids` (product id -> igdb_id)."""

    def search(db, pid, t, limit=10, **kw):
        if searches is not None:
            searches.append(t)
        return [{"id": i, "name": n} for n, i in games.items()]

    def add(db, pid, igdb_id):
        game = db.get(IGDBGame, igdb_id)
        if not game:
            game = IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={"game_type": 0})
            db.add(game)
            db.flush()
        return game

    monkeypatch.setattr(matching, "search_games", search)
    monkeypatch.setattr(matching, "add_game_by_id", add)
    monkeypatch.setattr(
        igdb_module, "get_games_by_ids", lambda db, pid, ids: [{"id": i, "name": f"G{i}", "game_type": 0} for i in ids]
    )
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)
    seen: list[tuple] = []
    monkeypatch.setattr(
        igdb_module, "external_game_map", lambda db, pid, uids, source: seen.append((uids, source)) or dict(ids or {})
    )
    return seen


def run_sync(client, factory, headers):
    response = client.post("/api/v1/sync/gog", headers=headers)
    assert response.status_code == 202, response.text
    with factory() as db:
        gog.run_sync(db, response.json()["id"])
        run = db.get(SyncRun, response.json()["id"])
        return run.status, run.summary, run.error_message


def expire_access(factory, pid):
    with factory() as db:
        creds = credentials_for(db, pid, "gog")
        creds["access_expires_at"] = (utcnow() - timedelta(minutes=5)).isoformat()
        save_credentials(db, pid, "gog", creds)


# ---------------------------------------------------------------------------------------------------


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
    body = connect(client, h, url).json()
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
    connect(client, h)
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
    connect(client, h)
    expire_access(factory, pid)
    assert client.post("/api/v1/integrations/gog/test", headers=h).status_code == 200
    refresh = [c for c in fake.calls if c[2].get("params", {}).get("grant_type") == "refresh_token"]
    assert len(refresh) == 1 and refresh[0][2]["params"]["refresh_token"] == "refresh-1"
    with factory() as db:
        creds = credentials_for(db, pid, "gog")
    assert creds["access_token"] == "access-2" and creds["refresh_token"] == "refresh-2"
    assert creds["username"] == "galaxy_fan" and creds["user_id"] == LOGIN_TOKEN
    # A still-valid access token is reused without another refresh.
    client.post("/api/v1/integrations/gog/test", headers=h)
    assert len([c for c in fake.calls if c[2].get("params", {}).get("grant_type") == "refresh_token"]) == 1


def test_failed_refresh_asks_to_reconnect_and_stops_auto_sync(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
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
    # Connecting again with a fresh code clears it.
    fake.refresh_status = 200
    connect(client, h)
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is False


def test_sync_paginates_filters_non_games_and_matches_by_gog_id_then_title(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [
        product(101, "Alpha"),
        product(102, "Beta Deluxe Edition"),
        product(103, "Gamma Soundtrack", is_game=False),
        product(104, "Mystery Game"),
        product(105, "Delta"),
    ]
    searches: list[str] = []
    seen = fake_igdb(monkeypatch, {"Beta": 2, "Delta": 4}, ids={"101": 1}, searches=searches)
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    pages = [c[2]["params"]["page"] for c in fake.calls if c[1].endswith("getFilteredProducts")]
    assert pages == [1, 2, 3]
    assert all(c[2]["headers"] == {"Authorization": "Bearer access-1"} for c in fake.calls[-3:])
    assert summary["gog_items"] == 5 and summary["matched_by_gog_id"] == 1 and summary["matched_by_title"] == 2
    assert summary["unmatched"] == 1 and summary["other_items"] == 1 and summary["removed"] == 0
    assert seen == [(["101", "102", "104", "105"], 5)]  # the soundtrack is never looked up
    assert "Beta" in searches and "Gamma Soundtrack" not in searches
    with factory() as db:
        rows = {r.product_id: r for r in db.scalars(select(GOGLibraryItem))}
        assert rows["101"].igdb_id == 1 and rows["101"].match_method == "gog_id"
        assert rows["102"].igdb_id == 2 and rows["102"].match_method == "exact_title"
        assert rows["103"].app_type == "other" and rows["103"].igdb_id is None
        assert rows["104"].igdb_id is None and rows["104"].app_type == "game"
        assert rows["101"].image_url == "https://images/101_product_card_v2_thumbnail_271.jpg"
    board = client.get("/api/v1/board", headers=h).json()
    owned = next(c for c in board["columns"] if c["name"] == "Owned")
    assert sorted(card["igdb_id"] for card in owned["cards"]) == [1, 2, 4]
    assert {s["platform"] for card in owned["cards"] for s in card["stores"]} == {"GOG"}
    unmatched = client.get("/api/v1/sync/gog/unmatched", headers=h).json()["items"]
    assert [i["title"] for i in unmatched] == ["Mystery Game"]
    assert [i["title"] for i in client.get("/api/v1/sync/gog/items", headers=h).json()["items"]][0] == "Alpha"


def test_unmatched_can_be_matched_manually_or_hidden(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(7, "Obscure"), product(8, "Tool")]
    fake_igdb(monkeypatch, {})
    run_sync(client, factory, h)

    def igdb_game(db, pid, igdb_id):
        game = IGDBGame(igdb_id=igdb_id, name="Obscure Game", raw_data={"game_type": 0})
        db.add(game)
        db.flush()
        return game

    monkeypatch.setattr(main, "add_game_by_id", igdb_game)
    assert client.post("/api/v1/sync/gog/items/7/match", json={"igdb_id": 70}, headers=h).json()["matched"] is True
    hidden = client.patch("/api/v1/sync/gog/items/8/classification", json={"app_type": "other"}, headers=h)
    assert hidden.json() == {"product_id": "8", "app_type": "other"}
    assert client.get("/api/v1/sync/gog/unmatched", headers=h).json()["items"] == []
    assert client.post("/api/v1/sync/gog/items/404/match", json={"igdb_id": 1}, headers=h).status_code == 404
    with factory() as db:
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 70)) is not None


def test_complete_response_removes_unowned_but_keeps_the_card(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta")]
    fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    assert run_sync(client, factory, h)[0] == "completed"
    fake.products = [product(1, "Alpha")]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["removed"] == 1
    with factory() as db:
        assert [r.product_id for r in db.scalars(select(GOGLibraryItem))] == ["1"]
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 2)) is not None


@pytest.mark.parametrize("failure", ["http_error", "partial", "no_products"])
def test_failed_or_partial_sync_removes_nothing(client, factory, fake, monkeypatch, failure):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta")]
    fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    assert run_sync(client, factory, h)[0] == "completed"
    if failure == "http_error":
        fake.library_status = 500
    elif failure == "partial":
        fake.products = [product(1, "Alpha")]
        fake.reported_total = 2
    else:
        fake.products = []
        fake.reported_total = 2
    status, summary, error = run_sync(client, factory, h)
    assert status == "failed" and error and summary["removed"] == 0
    with factory() as db:
        assert sorted(r.product_id for r in db.scalars(select(GOGLibraryItem))) == ["1", "2"]


def test_a_rejected_refresh_during_sync_fails_the_run_and_flags_reconnect(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha")]
    fake_igdb(monkeypatch, {})
    expire_access(factory, pid)
    fake.refresh_status = 401
    status, _, error = run_sync(client, factory, h)
    assert status == "failed" and error == gog.EXPIRED
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is True


def test_igdb_failure_keeps_the_row_for_a_retry(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha")]
    fake_igdb(monkeypatch, {})

    def boom(*a, **k):
        raise gog.IGDBError("down")

    monkeypatch.setattr(igdb_module, "external_game_map", boom)
    monkeypatch.setattr(matching, "search_games", boom)
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["igdb_lookup_errors"] == 2 and summary["unmatched"] == 1


def test_profiles_are_isolated_and_secrets_never_leak(client, factory, fake, monkeypatch):
    a, ha = new_profile(client, "Alice")
    b, hb = new_profile(client, "Bob")
    connect(client, ha)
    fake.products = [product(1, "Alpha")]
    fake_igdb(monkeypatch, {"Alpha": 1})
    assert run_sync(client, factory, ha)[0] == "completed"
    assert client.get("/api/v1/integrations", headers=hb).json()["gog"]["configured"] is False
    assert client.post("/api/v1/sync/gog", headers=hb).status_code == 409
    assert client.get("/api/v1/sync/gog/items", headers=hb).json() == {"items": []}
    assert client.post("/api/v1/sync/gog/items/1/match", json={"igdb_id": 1}, headers=hb).status_code == 404
    assert (
        client.patch("/api/v1/sync/gog/items/1/classification", json={"app_type": "other"}, headers=hb).status_code
        == 404
    )
    assert client.get("/api/v1/export.json", headers=hb).json()["games"] == []
    exported = client.get("/api/v1/export.json", headers=ha).text + client.get("/api/v1/export.csv", headers=ha).text
    for secret in ("access-1", "refresh-1", LOGIN_TOKEN, CODE, gog.CLIENT_SECRET, "me@example.com", "galaxy_fan"):
        assert secret not in exported
    with factory() as db:
        assert db.get(GOGLibraryItem, (b, "1")) is None


def test_detail_stats_and_export_include_gog(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta")]
    fake_igdb(monkeypatch, {"Alpha": 1, "Beta": 2})
    run_sync(client, factory, h)
    detail = client.get("/api/v1/games/1", headers=h).json()
    assert detail["stores"] == [
        {
            "platform": "GOG",
            "app_id": "1",
            "title": "Alpha",
            "playtime_forever": None,
            "last_played_at": None,
            "image_url": "https://images/1_product_card_v2_thumbnail_271.jpg",
            "trophy_progress": None,
            "platinum": False,
            "perfect": False,
        }
    ]
    stats = client.get("/api/v1/stats", headers=h).json()
    assert stats["store_counts"] == {"steam": 0, "playstation": 0, "gog": 2}
    assert stats["playtime"]["total_minutes"] == 0 and stats["playtime"]["played_games"] == 0
    document = client.get("/api/v1/export.json", headers=h).json()
    by_id = {g["igdb_id"]: g for g in document["games"]}
    assert by_id[1]["gog"] == [{"product_id": "1", "title": "Alpha"}]
    rows = list(csv.DictReader(io.StringIO(client.get("/api/v1/export.csv", headers=h).text)))
    assert {r["igdb_id"]: r["gog_product_id"] for r in rows} == {"1": "1", "2": "2"}


def test_auto_sync_includes_gog(client, factory, monkeypatch):
    monkeypatch.setenv("AUTO_SYNC_HOURS", "24")
    get_settings.cache_clear()
    main._auto_sync_checked.clear()
    started: list[int] = []
    monkeypatch.setattr(main, "_run_sync_task", started.append)
    pid, h = new_profile(client)
    with factory() as db:
        save_credentials(db, pid, "igdb", {"client_id": "i", "client_secret": "s"})
        save_credentials(db, pid, "gog", {"refresh_token": "r", "access_token": "a"})
    client.get("/api/v1/board", headers=h)
    with factory() as db:
        assert [r.platform for r in db.scalars(select(SyncRun))] == ["gog"]
    assert len(started) == 1
    get_settings.cache_clear()


def test_deleting_a_profile_removes_its_gog_rows(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    with factory() as db:
        db.add(GOGLibraryItem(profile_id=pid, product_id="1", source_title="X", raw_data={}))
        db.commit()
    assert client.delete(f"/api/v1/profiles/{pid}").status_code == 204
    with factory() as db:
        assert db.scalars(select(GOGLibraryItem)).all() == []
        assert db.scalars(select(IntegrationCredential)).all() == []


def test_stats_count_a_game_on_gog_and_steam_once_each(client, factory):
    with factory() as db:
        profile, (backlog, _) = make_profile(db, "Me")
        add_card(db, profile, backlog, 1, "Alpha")
        db.add(GOGLibraryItem(profile_id=profile.id, product_id="9", source_title="Alpha", igdb_id=1, raw_data={}))
        db.commit()
    body = client.get("/api/v1/stats", headers={HEADER: str(profile.id)}).json()
    assert body["store_counts"] == {"steam": 0, "playstation": 0, "gog": 1}


def test_migration_0008_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0007_steam_achievements")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='gog_library_items'").fetchone()
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns("gog_library_items")},
            sorted(i["name"] for i in insp.get_indexes("gog_library_items")),
            insp.get_pk_constraint("gog_library_items")["constrained_columns"],
        )

    assert shape(migrated) == shape(fresh)
    with sqlite3.connect(db_file) as con:
        con.execute(
            "INSERT INTO gog_library_items (profile_id,product_id,source_title,app_type,raw_data,"
            "first_seen_at,last_seen_at,updated_at) VALUES (1,'1','X','game','{}','2026-01-01','2026-01-01','2026-01-01')"
        )
    alembic("downgrade", "0007_steam_achievements")


# ---------------------------------------------------------------------------------------------------
# review fixes


def test_resync_keeps_what_the_user_classified(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(8, "Tool"), product(9, "Soundtrack Disc", is_game=False)]
    fake_igdb(monkeypatch, {})
    run_sync(client, factory, h)
    assert (
        client.patch("/api/v1/sync/gog/items/8/classification", json={"app_type": "other"}, headers=h).status_code
        == 200
    )
    assert (
        client.patch("/api/v1/sync/gog/items/9/classification", json={"app_type": "game"}, headers=h).status_code == 200
    )
    assert run_sync(client, factory, h)[0] == "completed"
    with factory() as db:
        assert db.get(GOGLibraryItem, (pid, "8")).app_type == "other"
        assert db.get(GOGLibraryItem, (pid, "9")).app_type == "game"
    assert [i["product_id"] for i in client.get("/api/v1/sync/gog/unmatched", headers=h).json()["items"]] == ["9"]


def test_a_rejected_library_request_flags_reconnect(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha")]
    fake_igdb(monkeypatch, {})
    fake.library_status = 401
    status, _, error = run_sync(client, factory, h)
    assert status == "failed" and error == gog.EXPIRED
    assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is True


def test_a_transient_refresh_failure_does_not_flag_reconnect(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    expire_access(factory, pid)
    for status, error in ((500, "server_error"), (400, "temporarily_unavailable")):
        fake.refresh_status, fake.token_error = status, error
        response = client.post("/api/v1/integrations/gog/test", headers=h)
        assert response.status_code == 502 and response.json()["detail"] != gog.EXPIRED
        assert client.get("/api/v1/integrations", headers=h).json()["gog"]["needs_reconnect"] is False


def test_a_concurrent_refresh_is_not_overwritten_by_the_reconnect_flag(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    expire_access(factory, pid)
    fake.refresh_status = 400

    def rejected_but_someone_else_refreshed(params):
        with factory() as other:  # another sync stores a successful refresh while ours is rejected
            save_credentials(
                other,
                pid,
                "gog",
                {"access_token": "newer", "access_expires_at": "2999-01-01T00:00:00+00:00", "refresh_token": "r-new"},
            )
        raise gog.GOGAuthError(gog.EXPIRED)

    gog._token_request, original = rejected_but_someone_else_refreshed, gog._token_request
    try:
        with factory() as db:
            assert gog._access_token(db, pid) == "newer"
            creds = credentials_for(db, pid, "gog")
            assert creds["refresh_token"] == "r-new" and "needs_reconnect" not in creds
    finally:
        gog._token_request = original


@pytest.mark.parametrize("total", ["many", [1], {"n": 1}])
def test_a_garbled_total_is_a_clear_error_not_a_crash(client, factory, fake, monkeypatch, total):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha")]
    fake.reported_total = total
    fake_igdb(monkeypatch, {})
    status, _, error = run_sync(client, factory, h)
    assert status == "failed" and error == "GOG returned an unexpected owned games list"


def test_the_reported_total_is_stored_as_reported(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake.products = [product(1, "Alpha"), product(2, "Beta"), product(3, "Gamma")]
    fake.reported_total = "3"  # GOG may send numbers as strings
    fake_igdb(monkeypatch, {})
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed"
    assert summary["gog_reported_count"] == 3 and summary["gog_unique_count"] == 3
