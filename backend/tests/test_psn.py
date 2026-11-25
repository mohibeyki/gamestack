import json
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import igdb as igdb_module
from app import main, matching, psn, steam
from app.database import Base, get_db
from app.integrations import credentials_for, save_credentials
from app.models import BoardCard, IGDBGame, IntegrationCredential, PSNLibraryItem, SyncRun, utcnow
from app.security import decrypt_secret

BACKEND = Path(__file__).resolve().parents[1]
HEADER = "X-Gamestack-Profile"
NPSSO = "a" * 64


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


def new_profile(client, name="Alice"):
    response = client.post("/api/v1/profiles", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"], {HEADER: str(response.json()["id"])}


class FakePSN:
    """Stands in for httpx.request; records calls and answers by URL."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.titles: list[dict] = []
        self.total: int | None = None
        self.page_size = 200
        self.reject_npsso = False
        self.refresh_status = 200
        self.token_n = 0
        self.purchased: list[dict] = []
        self.purchased_status = 200
        self.trophies: list[dict] = []
        self.trophy_status = 200
        self.links: dict[str, list[str]] = {}
        # npCommunicationId -> (trophy definitions, the account's earned state); unknown lists are empty.
        self.trophy_lists: dict[str, tuple[list[dict], list[dict]]] = {}
        self.trophy_list_status = 200
        self.trophy_list_fails: set[str] = set()  # lists answering 404 while the others work
        self.statuses: list[int] = []  # forced statuses for the next gamelist calls (rate-limit tests)

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        req = httpx.Request(method, url)
        if url.endswith("/oauth/authorize"):
            if self.reject_npsso:
                return httpx.Response(200, request=req)
            return httpx.Response(302, headers={"location": f"{psn.REDIRECT_URI}?code=v3.abc"}, request=req)
        if url.endswith("/oauth/token"):
            if kw["data"]["grant_type"] == "refresh_token" and self.refresh_status != 200:
                return httpx.Response(self.refresh_status, json={"error": "invalid_grant"}, request=req)
            self.token_n += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{self.token_n}",
                    "expires_in": 3599,
                    "refresh_token": f"refresh-{self.token_n}",
                    "refresh_token_expires_in": 5184000,
                },
                request=req,
            )
        if "profile2" in url:
            return httpx.Response(200, json={"profile": {"onlineId": "PlayerOne"}}, request=req)
        if url.endswith("/graphql/v1/op"):
            if self.purchased_status != 200:
                return httpx.Response(self.purchased_status, request=req)
            variables = json.loads(kw["params"]["variables"])
            start, size = variables["start"], variables["size"]
            page = self.purchased[start : start + size]
            return httpx.Response(200, json={"data": {"purchasedTitlesRetrieve": {"games": page}}}, request=req)
        if "/npCommunicationIds/" in url:
            if self.trophy_list_status != 200:
                return httpx.Response(self.trophy_list_status, request=req)
            np_id = url.split("/npCommunicationIds/")[1].split("/")[0]
            if np_id in self.trophy_list_fails:
                return httpx.Response(404, request=req)
            defined, earned = self.trophy_lists.get(np_id, ([], []))
            assert kw["params"]["npServiceName"] in ("trophy", "trophy2")
            return httpx.Response(200, json={"trophies": earned if "/users/me/" in url else defined}, request=req)
        if url.endswith("/titles/trophyTitles"):
            ids = kw["params"]["npTitleIds"].split(",")
            assert len(ids) <= psn.LINK_BATCH
            titles = [
                {"npTitleId": tid, "trophyTitles": [{"npCommunicationId": np} for np in self.links[tid]]}
                for tid in ids
                if tid in self.links
            ]
            return httpx.Response(200, json={"titles": titles}, request=req)
        if url.endswith("/trophyTitles"):
            if self.trophy_status != 200:
                return httpx.Response(self.trophy_status, request=req)
            return httpx.Response(
                200, json={"trophyTitles": self.trophies, "totalItemCount": len(self.trophies)}, request=req
            )
        if "gamelist" in url:
            if self.statuses:
                return httpx.Response(self.statuses.pop(0), headers={"retry-after": "1"}, request=req)
            offset = int(kw["params"]["offset"])
            page = self.titles[offset : offset + self.page_size]
            nxt = offset + self.page_size if offset + self.page_size < len(self.titles) else None
            total = len(self.titles) if self.total is None else self.total
            return httpx.Response(200, json={"titles": page, "nextOffset": nxt, "totalItemCount": total}, request=req)
        raise AssertionError(f"unexpected request {url}")


@pytest.fixture
def fake(monkeypatch):
    f = FakePSN()
    monkeypatch.setattr(psn.httpx, "request", f)
    return f


def title(
    tid, name, category, duration, concept=None, plays=1, first="2024-01-01T10:00:00Z", last="2024-02-01T10:00:00Z"
):
    return {
        "titleId": tid,
        "name": name,
        "category": category,
        "playCount": plays,
        "playDuration": duration,
        "firstPlayedDateTime": first,
        "lastPlayedDateTime": last,
        "imageUrl": f"https://img/{tid}.png",
        "concept": {"id": concept, "name": name} if concept else None,
    }


def connect(client, headers):
    response = client.put("/api/v1/integrations/psn", json={"npsso": NPSSO}, headers=headers)
    assert response.status_code == 200, response.text
    return response


def fake_igdb(monkeypatch, games: dict[str, int], *, store: dict[str, int] | None = None, alt=None, searches=None):
    """Replace IGDB: title search returns `games` (name -> igdb_id) with optional alternative names, the
    PlayStation Store id lookup returns `store`, and add_game_by_id creates the row."""

    def search(db, pid, t, limit=10, **kw):
        if searches is not None:
            searches.append((t, kw.get("platforms")))
        return [
            {"id": i, "name": n, "alternative_names": [{"name": a} for a in (alt or {}).get(n, [])]}
            for n, i in games.items()
        ]

    monkeypatch.setattr(matching, "search_games", search)
    monkeypatch.setattr(igdb_module, "external_game_map", lambda db, pid, uids, source: dict(store or {}))

    def add(db, pid, igdb_id):
        game = db.get(IGDBGame, igdb_id)
        if not game:
            game = IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={"game_type": 0})
            db.add(game)
            db.flush()
        return game

    monkeypatch.setattr(matching, "add_game_by_id", add)
    monkeypatch.setattr(
        igdb_module, "get_games_by_ids", lambda db, pid, ids: [{"id": i, "name": f"G{i}", "game_type": 0} for i in ids]
    )
    monkeypatch.setattr(igdb_module, "refresh_time_to_beat", lambda *a, **k: None)


def run_sync(client, factory, headers):
    response = client.post("/api/v1/sync/psn", headers=headers)
    assert response.status_code == 202, response.text
    with factory() as db:
        psn.run_sync(db, response.json()["id"])
        run = db.get(SyncRun, response.json()["id"])
        return run.status, run.summary, run.error_message


@pytest.fixture(autouse=True)
def no_background(monkeypatch):
    monkeypatch.setattr(main, "_run_sync_task", lambda run_id: None)


# ---------------------------------------------------------------------------------------------------


def test_parse_npsso_accepts_bare_token_and_json_blob():
    assert psn.parse_npsso(f"  {NPSSO}\n") == NPSSO
    assert psn.parse_npsso(json.dumps({"npsso": NPSSO})) == NPSSO
    assert psn.parse_npsso(f'{{\n  "npsso": "{NPSSO}"\n}}\n') == NPSSO
    for bad in ["", "short", "{}", '{"npsso": "x"}', "not a token!" * 8, "{broken"]:
        with pytest.raises(ValueError, match="doesn't look like an NPSSO"):
            psn.parse_npsso(bad)


def test_bad_npsso_is_a_400_and_rejected_one_is_a_502(client, fake):
    _, h = new_profile(client)
    bad = client.put("/api/v1/integrations/psn", json={"npsso": "nope"}, headers=h)
    assert bad.status_code == 400 and "NPSSO" in bad.json()["detail"]
    fake.reject_npsso = True
    rejected = client.put("/api/v1/integrations/psn", json={"npsso": NPSSO}, headers=h)
    assert rejected.status_code == 502
    assert "rejected the NPSSO" in rejected.json()["detail"]
    assert client.get("/api/v1/integrations", headers=h).json()["psn"]["configured"] is False


def test_duration_parsing():
    assert psn.parse_duration_minutes("PT12H3M4S") == 12 * 60 + 3
    assert psn.parse_duration_minutes("PT45S") == 0
    assert psn.parse_duration_minutes("PT90M") == 90
    assert psn.parse_duration_minutes("P1DT2H") == 26 * 60
    assert psn.parse_duration_minutes("PT1H") == 60
    assert psn.parse_duration_minutes(None) == 0
    assert psn.parse_duration_minutes("garbage") == 0


def test_title_cleanup():
    cases = {
        "Horizon Zero Dawn™": "Horizon Zero Dawn",
        "Ghost of Tsushima PS4": "Ghost of Tsushima",
        "Control (PS5)": "Control",
        "Death Stranding - PS4 & PS5": "Death Stranding",
        "Hades PS4™ & PS5™": "Hades",
        "Returnal®": "Returnal",
        "God of War": "God of War",
    }
    for raw, expected in cases.items():
        assert matching.clean_title(raw) == expected


def test_connect_stores_tokens_never_the_npsso(client, factory, fake):
    pid, h = new_profile(client)
    body = connect(client, h).json()
    assert body == {"configured": True, "online_id": "PlayerOne"}
    with factory() as db:
        row = db.get(IntegrationCredential, (pid, "psn"))
        assert NPSSO not in row.encrypted_payload
        stored = json.loads(decrypt_secret(row.encrypted_payload))
    assert set(stored) == {
        "access_token", "access_expires_at", "refresh_token", "refresh_expires_at", "online_id",
    }  # fmt: skip
    assert NPSSO not in json.dumps(stored)
    assert stored["refresh_token"] == "refresh-1"
    status = client.get("/api/v1/integrations", headers=h).json()["psn"]
    assert status["configured"] is True and status["online_id"] == "PlayerOne" and status["expires_at"]
    method, url, kw = fake.calls[0]
    assert kw["headers"] == {"Cookie": f"npsso={NPSSO}"} and kw["follow_redirects"] is False
    assert kw["params"]["client_id"] == psn.CLIENT_ID
    assert parse_qs("x=" + kw["params"]["scope"])["x"] == [psn.SCOPE]
    assert client.get("/api/v1/integrations", headers=h).json()["steam"]["configured"] is False


def test_test_endpoint_and_disconnect(client, fake):
    _, h = new_profile(client)
    assert client.post("/api/v1/integrations/psn/test", headers=h).status_code == 409
    connect(client, h)
    ok = client.post("/api/v1/integrations/psn/test", headers=h)
    assert ok.json() == {"connected": True, "online_id": "PlayerOne"}
    assert client.delete("/api/v1/integrations/psn", headers=h).status_code == 204
    assert client.get("/api/v1/integrations", headers=h).json()["psn"] == {
        "configured": False,
        "online_id": None,
        "expires_at": None,
        "needs_reconnect": False,
    }
    assert client.post("/api/v1/sync/psn", headers=h).status_code == 409


def test_expired_access_token_is_refreshed_and_persisted(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    with factory() as db:
        creds = credentials_for(db, pid, "psn")
        creds["access_expires_at"] = (utcnow() - timedelta(minutes=5)).isoformat()
        save_credentials(db, pid, "psn", creds)
    assert client.post("/api/v1/integrations/psn/test", headers=h).status_code == 200
    refresh = [c for c in fake.calls if c[2].get("data", {}).get("grant_type") == "refresh_token"]
    assert len(refresh) == 1
    assert refresh[0][2]["data"]["refresh_token"] == "refresh-1"
    with factory() as db:
        creds = credentials_for(db, pid, "psn")
    assert creds["access_token"] == "access-2" and creds["refresh_token"] == "refresh-2"
    assert creds["online_id"] == "PlayerOne"
    # A still-valid access token is reused without another refresh.
    client.post("/api/v1/integrations/psn/test", headers=h)
    assert len([c for c in fake.calls if c[2].get("data", {}).get("grant_type") == "refresh_token"]) == 1


def test_expired_refresh_token_gives_a_clear_message(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    with factory() as db:
        creds = credentials_for(db, pid, "psn")
        creds["access_expires_at"] = (utcnow() - timedelta(minutes=5)).isoformat()
        save_credentials(db, pid, "psn", creds)
    fake.refresh_status = 400
    response = client.post("/api/v1/integrations/psn/test", headers=h)
    assert response.status_code == 502
    assert response.json()["detail"] == psn.EXPIRED
    # Past the refresh token's own expiry the profile counts as not connected.
    with factory() as db:
        creds = credentials_for(db, pid, "psn")
        creds["refresh_expires_at"] = (utcnow() - timedelta(days=1)).isoformat()
        save_credentials(db, pid, "psn", creds)
    assert client.get("/api/v1/integrations", headers=h).json()["psn"]["configured"] is False
    assert client.post("/api/v1/sync/psn", headers=h).status_code == 409


def test_sync_merges_ps4_and_ps5_by_concept_and_sums_playtime(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.titles = [
        title("CUSA1", "Cool Game PS4", "ps4_game", "PT2H30M", concept=77, plays=3, first="2024-01-01T00:00:00Z", last="2024-03-01T00:00:00Z"),
        title("PPSA1", "Cool Game", "ps5_native_game", "PT1H30M", concept=77, plays=2, first="2023-06-01T00:00:00Z", last="2024-02-01T00:00:00Z"),
        title("CUSA9", "Solo PS4", "ps4_game", "PT10M"),
    ]  # fmt: skip
    for item in fake.titles[:2]:
        item["concept"]["name"] = "Cool Game"
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["psn_items"] == 2 and summary["psn_reported_count"] == 3
    assert summary["unmatched"] == 2 and summary["removed"] == 0
    with factory() as db:
        merged = db.get(PSNLibraryItem, (pid, "concept:77"))
        assert merged.platforms == "PS4,PS5"
        assert merged.playtime_forever == 240 and merged.play_count == 5
        assert merged.first_played_at.year == 2023 and merged.last_played_at.month == 3
        assert merged.source_title == "Cool Game"
        assert db.get(PSNLibraryItem, (pid, "CUSA9")).platforms == "PS4"
    items = client.get("/api/v1/sync/psn/items", headers=h).json()["items"]
    assert [i["title_id"] for i in items] == ["concept:77", "CUSA9"]
    assert set(items[0]) == {
        "title_id",
        "title",
        "app_type",
        "igdb_id",
        "platforms",
        "playtime_forever",
        "last_played_at",
        "sources",
        "owned",
        "ps_plus",
        "image_url",
        "trophy_progress",
        "platinum",
    }
    assert items[0]["sources"] == ["played"]
    unmatched = client.get("/api/v1/sync/psn/unmatched", headers=h).json()["items"]
    assert [i["title"] for i in unmatched] == ["Cool Game", "Solo PS4"]
    assert set(unmatched[0]) == {
        "title_id",
        "title",
        "app_type",
        "platforms",
        "playtime_forever",
        "sources",
        "ps_plus",
        "image_url",
        "trophy_progress",
        "platinum",
    }
    assert unmatched[0]["platforms"] == ["PS4", "PS5"]
    assert unmatched[1]["platforms"] == ["PS4"]


def test_cleaned_exact_title_match_creates_an_owned_card_and_board_stores(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {"Horizon Zero Dawn": 900, "Horizon Zero Dawn Complete": 901})
    fake.titles = [title("CUSA2", "Horizon Zero Dawn™ PS4", "ps4_game", "PT3H", concept=5)]
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["matched_by_platform_search"] == 1 and summary["unmatched"] == 0 and summary["other_items"] == 0
    board = client.get("/api/v1/board", headers=h).json()
    owned = next(c for c in board["columns"] if c["name"] == "Owned")
    assert [c["igdb_id"] for c in owned["cards"]] == [900]
    assert owned["cards"][0]["stores"] == [
        {
            "platform": "PlayStation",
            "app_id": "concept:5",
            "title": "Horizon Zero Dawn™ PS4",
            "playtime_forever": 180,
            "last_played_at": "2024-02-01T10:00:00+00:00",
            "platforms": ["PS4"],
            "image_url": "https://img/CUSA2.png",
            "trophy_progress": None,
            "platinum": False,
            "perfect": False,
            "ps_plus": False,
            "owned": False,
            "last_trophy_at": None,
        }
    ]
    detail = client.get("/api/v1/games/900", headers=h).json()
    assert detail["stores"][0]["platform"] == "PlayStation"
    with factory() as db:
        assert db.get(PSNLibraryItem, (pid, "concept:5")).match_method == "platform_search"
    # A second sync counts it as already matched and does not search again.
    status, summary, _ = run_sync(client, factory, h)
    assert summary["already_matched"] == 1 and summary["matched_by_platform_search"] == 0


def test_igdb_errors_are_counted_and_sync_continues(client, factory, fake, monkeypatch):
    _, h = new_profile(client)
    connect(client, h)

    def boom(*_a, **_k):
        raise steam.IGDBError("IGDB down")

    monkeypatch.setattr(matching, "search_games", boom)
    monkeypatch.setattr(igdb_module, "external_game_map", lambda *a: {})
    fake.titles = [title("CUSA3", "Whatever", "ps4_game", "PT1H")]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["igdb_lookup_errors"] == 1 and summary["unmatched"] == 1


def test_partial_played_list_is_skipped_without_deleting(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id="concept:1", source_title="Keep", raw_data={}))
        db.commit()
    fake.titles = [title("CUSA4", "New", "ps4_game", "PT1H")]
    fake.total = 5
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["skipped_sources"] == [
        {"source": "played", "error": "PlayStation returned a partial library; existing data was left unchanged"}
    ]
    with factory() as db:
        assert db.get(PSNLibraryItem, (pid, "concept:1")) is not None
        assert db.get(PSNLibraryItem, (pid, "CUSA4")) is None


def test_pagination_and_removal_of_absent_rows_keeps_the_card(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.page_size = 2
    fake.titles = [title(f"CUSA{i}", f"Game {i}", "ps4_game", "PT1H") for i in range(5)]
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["psn_items"] == 5 and summary["psn_reported_count"] == 5
    assert len([c for c in fake.calls if "gamelist" in c[1]]) == 3
    with factory() as db:
        db.add(IGDBGame(igdb_id=50, name="Gone", raw_data={}))
        db.flush()
        db.add(PSNLibraryItem(profile_id=pid, title_id="concept:gone", source_title="Gone", igdb_id=50, raw_data={}))
        db.commit()
        main.ensure_card(db, pid, db.get(IGDBGame, 50), default_column="owned")
        db.commit()
    status, summary, _ = run_sync(client, factory, h)
    assert summary["removed"] == 1
    with factory() as db:
        assert db.get(PSNLibraryItem, (pid, "concept:gone")) is None
        assert db.scalar(select(BoardCard).where(BoardCard.igdb_id == 50)) is not None


def test_unexpected_errors_do_not_leak_details(client, factory, fake, monkeypatch):
    _, h = new_profile(client)
    connect(client, h)
    monkeypatch.setattr(psn, "fetch_played", lambda token: 1 / 0)
    status, _, error = run_sync(client, factory, h)
    assert status == "failed" and error == "Sync failed unexpectedly; check server logs."


def test_classify_match_and_profile_isolation(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    _, other = new_profile(client, "Bob")
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id="concept:42", source_title="Mystery", raw_data={}))
        db.commit()
    fake_igdb(monkeypatch, {})
    monkeypatch.setattr(main, "add_game_by_id", lambda db, p, i: _make_game(db, i))

    def encoded(path):
        return f"/api/v1/sync/psn/items/{path}"

    # The frontend percent-encodes the colon.
    for suffix, call in (
        ("classification", lambda u, hh: client.patch(u, json={"app_type": "other"}, headers=hh)),
        ("match", lambda u, hh: client.post(u, json={"igdb_id": 4242}, headers=hh)),
    ):
        assert call(encoded(f"concept%3A42/{suffix}"), other).status_code == 404
        assert call(encoded(f"concept:42/{suffix}"), other).status_code == 404
    assert client.patch(encoded("concept:nope/classification"), json={"app_type": "game"}, headers=h).status_code == 404
    assert client.patch(encoded("concept:42/classification"), json={"app_type": "bogus"}, headers=h).status_code == 422

    changed = client.patch(encoded("concept%3A42/classification"), json={"app_type": "other"}, headers=h)
    assert changed.json() == {"title_id": "concept:42", "app_type": "other"}
    assert client.get("/api/v1/sync/psn/unmatched", headers=h).json()["items"] == []
    client.patch(encoded("concept:42/classification"), json={"app_type": "game"}, headers=h)
    assert len(client.get("/api/v1/sync/psn/unmatched", headers=h).json()["items"]) == 1
    assert client.get("/api/v1/sync/psn/items", headers=other).json()["items"] == []

    matched = client.post(encoded("concept%3A42/match"), json={"igdb_id": 4242}, headers=h)
    assert matched.status_code == 200 and matched.json()["matched"] is True
    assert matched.json()["game"]["igdb_id"] == 4242
    with factory() as db:
        row = db.get(PSNLibraryItem, (pid, "concept:42"))
        assert row.igdb_id == 4242 and row.match_method == "manual"
        assert db.scalar(select(BoardCard).where(BoardCard.profile_id == pid, BoardCard.igdb_id == 4242))


def _make_game(db, igdb_id):
    game = db.get(IGDBGame, igdb_id) or IGDBGame(igdb_id=igdb_id, name=f"G{igdb_id}", raw_data={"game_type": 0})
    db.add(game)
    db.flush()
    return game


def test_double_start_is_refused_per_platform(client, factory, fake):
    pid, h = new_profile(client)
    assert client.post("/api/v1/sync/psn", headers=h).status_code == 409
    connect(client, h)
    first = client.post("/api/v1/sync/psn", headers=h)
    assert first.status_code == 202
    second = client.post("/api/v1/sync/psn", headers=h)
    assert second.status_code == 409 and second.json()["detail"] == "A PlayStation sync is already in progress"
    # A Steam run does not block PlayStation, and vice versa.
    with factory() as db:
        db.add(SyncRun(profile_id=pid, platform="steam", status="running", summary={}))
        db.commit()
    runs = client.get("/api/v1/sync/runs", headers=h).json()["runs"]
    assert {r["platform"] for r in runs} == {"psn", "steam"}
    # A stale one is failed and replaced.
    with factory() as db:
        run = db.get(SyncRun, first.json()["id"])
        run.started_at = utcnow() - timedelta(hours=2)
        db.commit()
    assert client.post("/api/v1/sync/psn", headers=h).status_code == 202


def test_deleting_a_profile_removes_its_psn_rows(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id="concept:1", source_title="X", raw_data={}))
        db.commit()
    assert client.delete(f"/api/v1/profiles/{pid}").status_code == 204
    with factory() as db:
        assert db.scalars(select(PSNLibraryItem)).all() == []


def test_migration_0005_matches_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0004_profiles")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='psn_library_items'").fetchone()
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def shape(engine):
        insp = inspect(engine)
        return (
            {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns("psn_library_items")},
            sorted(i["name"] for i in insp.get_indexes("psn_library_items")),
            insp.get_pk_constraint("psn_library_items")["constrained_columns"],
        )

    assert shape(migrated) == shape(fresh)
    with sqlite3.connect(db_file) as con:
        con.execute(
            "INSERT INTO psn_library_items (profile_id,title_id,source_title,platforms,app_type,raw_data,"
            "first_seen_at,last_seen_at,updated_at) VALUES (1,'concept:1','X','PS5','game','{}',"
            "'2026-01-01','2026-01-01','2026-01-01')"
        )
    alembic("downgrade", "0004_profiles")
