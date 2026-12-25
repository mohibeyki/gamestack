import hashlib
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app import igdb, library, main
from app.config import get_settings
from app.database import get_db
from app.models import BoardCard, IGDBGame, IGDBQueryCache, Profile, SteamLibraryItem, utcnow

H: dict[str, str] = {}


@pytest.fixture
def client(factory):
    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app, base_url="http://localhost") as c:
        yield c
    main.app.dependency_overrides.clear()


def columns(client):
    return {c["name"]: c["id"] for c in client.get("/api/v1/board", headers=H).json()["columns"]}


def test_missing_encryption_key_is_a_clear_error_not_a_500(client, settings_env):
    settings_env(app_encryption_key="")
    response = client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=H)
    assert response.status_code == 503
    assert "APP_ENCRYPTION_KEY" in response.json()["detail"]


def test_key_mismatch_is_reported_clearly(client, settings_env):
    saved = client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=H)
    assert saved.status_code == 200
    from cryptography.fernet import Fernet

    settings_env(app_encryption_key=Fernet.generate_key().decode())
    response = client.get("/api/v1/integrations", headers=H)
    assert response.status_code == 503
    assert "cannot be decrypted" in response.json()["detail"]


def test_api_docs_are_not_exposed_by_default(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_add_game_and_manual_match_use_the_right_columns(client, factory, monkeypatch):
    ids = columns(client)

    def fake_add(db, igdb_id):
        game = db.get(IGDBGame, igdb_id)
        if not game:
            game = IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", raw_data={"game_type": 1 if igdb_id == 9 else 0})
            db.add(game)
            db.flush()
        return game

    monkeypatch.setattr(library, "add_game_by_id", fake_add)
    added = client.post("/api/v1/games", json={"igdb_id": 5}, headers=H)
    assert added.status_code == 201 and added.json()["is_dlc"] is False
    dlc = client.post("/api/v1/games", json={"igdb_id": 9}, headers=H)
    assert dlc.json() == {**dlc.json(), "card_id": None, "is_dlc": True}
    with factory() as db:
        uid = db.scalar(select(Profile.id))
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 5))
        assert card.column_id == ids["Wishlist"]
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 9)) is None
        db.add(SteamLibraryItem(profile_id=uid, app_id="77", source_title="Seven", raw_data={}))
        db.commit()
    matched = client.post("/api/v1/sync/steam/items/77/match", json={"igdb_id": 7}, headers=H)
    assert matched.status_code == 200
    with factory() as db:
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 7)).column_id == ids["Owned"]
        assert db.get(SteamLibraryItem, (uid, "77")).match_method == "manual"
    assert client.post("/api/v1/sync/steam/items/nope/match", json={"igdb_id": 7}, headers=H).status_code == 404


def test_cache_write_race_between_users_is_harmless(factory, settings_env, monkeypatch):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(igdb, "_token", lambda *_: ("id", "tok"))
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    query = "fields id; limit 1;"
    key = hashlib.sha256(f"games\0{query}".encode()).hexdigest()

    def post(*_, **__):
        with factory() as other:
            other.add(IGDBQueryCache(cache_key=key, query_text=query, raw_data=[{"id": 1}], fetched_at=utcnow()))
            other.commit()
        return httpx.Response(200, json=[{"id": 1}])

    monkeypatch.setattr(igdb.httpx, "post", post)
    with factory() as db:
        assert igdb._request(db, 1, query) == [{"id": 1}]
        assert db.get(IGDBQueryCache, key) is not None


def test_caching_an_answer_leaves_the_callers_session_alone_and_prunes_old_ones(factory, settings_env, monkeypatch):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(igdb, "_token", lambda *_: ("id", "tok"))
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    monkeypatch.setattr(igdb.httpx, "post", lambda *_, **__: httpx.Response(200, json=[{"id": 2}]))
    ttl = timedelta(hours=get_settings().igdb_cache_ttl_hours)
    with factory() as db:
        db.add(IGDBQueryCache(cache_key="old", query_text="q", raw_data=[], fetched_at=utcnow() - ttl - timedelta(1)))
        db.commit()
        pending = Profile()
        db.add(pending)
        assert igdb._request(db, 1, "fields id; limit 2;") == [{"id": 2}]
        assert pending in db.new
        assert db.get(IGDBQueryCache, "old") is None
        assert [row.raw_data for row in db.scalars(select(IGDBQueryCache))] == [[{"id": 2}]]


def test_upsert_retries_once_after_losing_an_insert_race(factory, monkeypatch):
    real = igdb._upsert_igdb_games
    calls = []

    def flaky(db, records):
        calls.append(1)
        if len(calls) == 1:
            raise IntegrityError("insert", {}, Exception("duplicate"))
        return real(db, records)

    monkeypatch.setattr(igdb, "_upsert_igdb_games", flaky)
    with factory() as db:
        saved = igdb.upsert_igdb_games(db, [{"id": 3, "name": "Three"}])
        assert [g.igdb_id for g in saved] == [3] and len(calls) == 2


def test_a_stale_answer_costs_one_short_attempt_when_igdb_fails(factory, settings_env, monkeypatch):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(igdb, "_token", lambda *_: ("id", "tok"))
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    sleeps, calls = [], []
    monkeypatch.setattr(igdb.time, "sleep", sleeps.append)

    def post(*_, **kwargs):
        calls.append(kwargs["timeout"])
        return httpx.Response(503)

    monkeypatch.setattr(igdb.httpx, "post", post)
    query = "fields id; limit 3;"
    key = hashlib.sha256(f"games\0{query}".encode()).hexdigest()
    old = utcnow() - timedelta(hours=get_settings().igdb_cache_ttl_hours + 1)
    with factory() as db:
        db.add(IGDBQueryCache(cache_key=key, query_text=query, raw_data=[{"id": 9}], fetched_at=old))
        db.commit()
        assert igdb._request(db, query, stale_ok=True) == [{"id": 9}]
        assert calls == [igdb.STALE_FALLBACK_TIMEOUT_SECONDS] and sleeps == []
        calls.clear()
        with pytest.raises(igdb.IGDBError):
            igdb._request(db, query)
        assert len(calls) == 4
