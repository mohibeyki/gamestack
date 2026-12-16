"""GET /upcoming: IGDB candidates (mocked), platforms, groups, date precision, library badge, caching."""

from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import select

from app import igdb, upcoming
from app.models import BoardCard, BoardColumn, DismissedGame, IGDBGame, Profile, PSNLibraryItem, SteamLibraryItem

TODAY = date(2026, 12, 15)
PC, PS5, PS4, XSX, SWITCH, SWITCH_2 = 6, 167, 48, 169, 130, 508


def ts(year, month, day):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


def release(when, platform=PC, fmt=0):
    return {"date": ts(*when), "date_format": fmt, "platform": platform}


def record(igdb_id, name, releases=None, platforms=(PC,), hypes=50, cover=True):
    return {
        "id": igdb_id,
        "name": name,
        "hypes": hypes,
        "platforms": [{"id": p, "name": f"P{p}"} for p in platforms],
        "release_dates": releases or [],
        "cover": {"id": igdb_id, "url": f"//images.igdb.com/t_thumb/{igdb_id}.jpg"} if cover else None,
    }


@pytest.fixture
def igdb_answer(monkeypatch):
    """IGDB is set up and answers with `answer.records`; `answer.queries` lists what was asked."""

    class Answer:
        records: list = []
        queries: list = []

    answer = Answer()
    answer.records, answer.queries = [], []
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)
    monkeypatch.setattr(igdb, "is_configured", lambda: True)

    def request(db, query, endpoint="games", ttl_hours=None):
        answer.queries.append(query)
        return answer.records if "first_release_date = null" not in query else []

    monkeypatch.setattr(igdb, "_request", request)
    return answer


def make_profile(db):
    user = Profile()
    db.add(user)
    db.flush()
    wishlist = BoardColumn(profile_id=user.id, name="Wishlist", position=1024)
    owned = BoardColumn(profile_id=user.id, name="Owned", position=2048)
    db.add_all([wishlist, owned])
    db.flush()
    return user, wishlist, owned


def titles_by_group(body):
    return {group["key"]: [g["title"] for g in group["games"]] for group in body["groups"]}


def test_groups_are_fixed_and_sorted_by_date(client, igdb_answer):
    igdb_answer.records = [
        record(1, "Later next year", [release((2027, 9, 9))]),
        record(2, "Later this month", [release((2026, 12, 28))]),
        record(3, "Out last week", [release((2026, 12, 8))]),
        record(4, "Too old", [release((2026, 11, 30))]),
        record(5, "February", [release((2027, 2, 10))]),
        record(6, "Out today", [release((2026, 12, 15))]),
        record(7, "Edge of window", [release((2026, 12, 1))]),
        record(8, "Two weeks ago", [release((2026, 12, 1))]),
    ]
    body = client.get("/api/v1/upcoming").json()
    assert [g["key"] for g in body["groups"]] == ["out-now", "this-month", "next-3-months", "next-year-and-later"]
    assert [g["label"] for g in body["groups"]] == ["Out now", "This month", "Next 3 months", "Next year and later"]
    assert titles_by_group(body) == {
        "out-now": ["Edge of window", "Two weeks ago", "Out last week", "Out today"],
        "this-month": ["Later this month"],
        "next-3-months": ["February"],
        "next-year-and-later": ["Later next year"],
    }
    assert body["today"] == "2026-12-15" and body["from"] == "2026-12-01" and body["count"] == 8 - 1
    assert body["groups"][0]["games"][0]["released"] is True
    assert body["groups"][1]["games"][0]["released"] is False


def test_later_this_year_and_tba(client, igdb_answer, monkeypatch):
    monkeypatch.setattr(upcoming, "today", lambda: date(2026, 5, 10))
    igdb_answer.records = [
        record(1, "Autumn", [release((2026, 10, 1))]),
        record(2, "Summer", [release((2026, 9, 4))]),
        record(3, "No date", [], hypes=90),
        record(4, "Only TBD", [release((2026, 9, 4), fmt=7)]),
    ]
    body = client.get("/api/v1/upcoming", params={"today": "2026-05-10"}).json()
    assert titles_by_group(body) == {"later-this-year": ["Summer", "Autumn"], "tba": ["No date", "Only TBD"]}
    tba = body["groups"][1]["games"][0]
    assert tba["release_date"] is None and tba["date_label"] == "TBA" and tba["date_precision"] == "tba"
    assert tba["released"] is False


def test_date_precision_labels(client, igdb_answer):
    igdb_answer.records = [
        record(1, "Year", [release((2027, 12, 31), fmt=2)]),
        record(2, "Quarter", [release((2027, 6, 30), fmt=4)]),
        record(3, "Month", [release((2027, 4, 30), fmt=1)]),
        record(4, "Day", [release((2027, 4, 2))]),
        record(5, "Legacy category", [{"date": ts(2027, 5, 31), "category": 2, "platform": PC}]),
        record(6, "Format object", [{"date": ts(2027, 8, 31), "date_format": {"id": 5}, "platform": PC}]),
    ]
    games = {g["title"]: g for group in client.get("/api/v1/upcoming").json()["groups"] for g in group["games"]}
    assert (games["Year"]["date_label"], games["Year"]["date_precision"]) == ("2027", "year")
    assert (games["Quarter"]["date_label"], games["Quarter"]["date_precision"]) == ("Q2 2027", "quarter")
    assert (games["Month"]["date_label"], games["Month"]["date_precision"]) == ("Apr 2027", "month")
    assert (games["Day"]["date_label"], games["Day"]["release_date"]) == ("Apr 2, 2027", "2027-04-02")
    assert games["Legacy category"]["date_label"] == "2027"
    assert games["Format object"]["date_label"] == "Q3 2027"


def test_the_date_follows_the_chosen_platforms(client, igdb_answer):
    igdb_answer.records = [
        record(
            1,
            "Staggered",
            [release((2027, 3, 1), PC), release((2027, 9, 9), PS5), release((2027, 1, 5), SWITCH)],
            platforms=(PC, PS5, SWITCH),
        ),
        record(2, "PC only", [release((2027, 3, 1), PC)], platforms=(PC,)),
        record(3, "Announced for PS5", [release((2027, 3, 1), PC)], platforms=(PC, PS5)),
    ]
    ps5 = client.get("/api/v1/upcoming", params={"platforms": "ps5"}).json()
    by_title = {g["title"]: g for group in ps5["groups"] for g in group["games"]}
    assert set(by_title) == {"Staggered", "Announced for PS5"}
    assert by_title["Staggered"]["release_date"] == "2027-09-09" and by_title["Staggered"]["platforms"] == ["PS5"]
    assert by_title["Announced for PS5"]["date_label"] == "TBA"
    both = client.get("/api/v1/upcoming", params={"platforms": "pc,switch"}).json()
    by_title = {g["title"]: g for group in both["groups"] for g in group["games"]}
    assert by_title["Staggered"]["release_date"] == "2027-01-05"
    assert by_title["Staggered"]["platforms"] == ["PC", "Switch"]
    assert "Announced for PS5" in by_title and by_title["Announced for PS5"]["platforms"] == ["PC"]


def test_default_platforms_come_from_the_connected_stores(client, igdb_answer, session_factory):
    igdb_answer.records = [
        record(1, "On PC", [release((2027, 3, 1))], platforms=(PC,)),
        record(2, "On PS5", [release((2027, 3, 1), PS5)], platforms=(PS5,)),
        record(3, "On Switch", [release((2027, 3, 1), SWITCH)], platforms=(SWITCH,)),
    ]
    everything = client.get("/api/v1/upcoming").json()
    assert everything["count"] == 3
    assert everything["platforms"]["selected"] == upcoming.ALL_PLATFORM_KEYS
    assert everything["platforms"]["from_stores"] is False
    assert [p["key"] for p in everything["platforms"]["available"]] == upcoming.ALL_PLATFORM_KEYS
    with session_factory() as db:
        user = db.scalars(select(Profile)).first()
        db.add(SteamLibraryItem(profile_id=user.id, app_id="1", source_title="A"))
        db.add(PSNLibraryItem(profile_id=user.id, title_id="PPSA1_00", source_title="B", platforms="PS5"))
        db.commit()
    mine = client.get("/api/v1/upcoming").json()
    assert mine["platforms"] == {
        "available": everything["platforms"]["available"],
        "selected": ["pc", "ps5", "ps4"],
        "from_stores": True,
    }
    assert sorted(g["title"] for group in mine["groups"] for g in group["games"]) == ["On PC", "On PS5"]
    chosen = client.get("/api/v1/upcoming", params={"platforms": "switch"}).json()
    assert chosen["platforms"]["selected"] == ["switch"] and chosen["platforms"]["from_stores"] is False
    assert [g["title"] for group in chosen["groups"] for g in group["games"]] == ["On Switch"]


def test_unknown_platform_is_rejected(client, igdb_answer):
    response = client.get("/api/v1/upcoming", params={"platforms": "pc,dreamcast"})
    assert response.status_code == 422 and "dreamcast" in response.json()["detail"]


def test_library_badge_and_listed_games_are_saved_for_the_game_page(client, igdb_answer, session_factory):
    igdb_answer.records = [
        record(1, "In my library", [release((2027, 3, 1))]),
        record(2, "Not mine", [release((2027, 3, 2))], cover=False),
    ]
    with session_factory() as db:
        user, wishlist, owned = make_profile(db)
        db.add(IGDBGame(igdb_id=1, name="In my library", raw_data={}))
        db.flush()
        card = BoardCard(profile_id=user.id, igdb_id=1, column_id=owned.id, position=1024)
        db.add(card)
        db.commit()
        card_id, column_id = card.id, owned.id
    games = client.get("/api/v1/upcoming").json()["groups"][0]["games"]
    assert games[0] == {
        "igdb_id": 1,
        "title": "In my library",
        "cover_url": "https://images.igdb.com/t_thumb/1.jpg",
        "release_date": "2027-03-01",
        "date_precision": "day",
        "date_label": "Mar 1, 2027",
        "released": False,
        "platforms": ["PC"],
        "library": {"card_id": card_id, "column_id": column_id, "status": "Owned"},
    }
    assert games[1]["library"] is None and games[1]["cover_url"] is None
    detail = client.get("/api/v1/games/2")
    assert detail.status_code == 200 and detail.json()["card"] is None


def test_adding_a_listed_game_puts_it_on_the_wishlist(client, igdb_answer, session_factory):
    igdb_answer.records = [record(2, "Not mine", [release((2027, 3, 2))])]
    with session_factory() as db:
        make_profile(db)
        db.commit()
    client.get("/api/v1/upcoming")
    added = client.post("/api/v1/games", json={"igdb_id": 2})
    assert added.status_code == 201
    game = client.get("/api/v1/upcoming").json()["groups"][0]["games"][0]
    assert game["library"]["status"] == "Wishlist"


def test_the_query_asks_for_notable_main_games_on_the_major_platforms(client, igdb_answer):
    client.get("/api/v1/upcoming")
    dated, undated = igdb_answer.queries
    for query in igdb_answer.queries:
        assert "game_type = (0,8,9)" in query and "cover != null" in query
        assert "platforms = (6,48,49,130,167,169,508)" in query
        assert "sort hypes desc" in query
    assert f"hypes >= {igdb.DATED_HYPES_MIN}" in dated and f"release_dates.date >= {ts(2026, 11, 30)}" in dated
    assert f"release_dates.date < {ts(2029, 1, 1)}" in dated
    assert f"hypes >= {igdb.UNDATED_HYPES_MIN}" in undated and "first_release_date = null" in undated


def test_the_same_query_is_shared_by_every_platform_choice(client, igdb_answer):
    client.get("/api/v1/upcoming", params={"platforms": "pc"})
    client.get("/api/v1/upcoming", params={"platforms": "switch"})
    assert igdb_answer.queries[:2] == igdb_answer.queries[2:]


def test_igdb_answers_are_cached_for_hours(client, monkeypatch, settings_env):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    monkeypatch.setattr(igdb, "_token_cache", {"id": ("token", 10**12)})
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["content"])
        return httpx.Response(
            200, json=[record(1, "Hades II", [release((2027, 3, 1))])], request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(igdb.httpx, "post", post)
    first = client.get("/api/v1/upcoming").json()
    assert len(calls) == 2 and first["count"] == 1
    assert client.get("/api/v1/upcoming").json() == first
    assert len(calls) == 2
    from datetime import timedelta

    from app.database import SessionLocal
    from app.models import IGDBQueryCache

    with SessionLocal() as db:
        for row in db.query(IGDBQueryCache):
            row.fetched_at = row.fetched_at - timedelta(hours=igdb.UPCOMING_TTL_HOURS + 1)
        db.commit()
    client.get("/api/v1/upcoming")
    assert len(calls) == 4


def test_igdb_not_set_up_and_igdb_down(client, monkeypatch, igdb_answer):
    monkeypatch.setattr(igdb, "is_configured", lambda: False)
    assert client.get("/api/v1/upcoming").status_code == 503
    monkeypatch.setattr(igdb, "is_configured", lambda: True)

    def down(*args, **kwargs):
        raise igdb.IGDBError("IGDB request failed after retries")

    monkeypatch.setattr(igdb, "_request", down)
    response = client.get("/api/v1/upcoming")
    assert response.status_code == 502 and response.json()["detail"] == "IGDB request failed after retries"


def test_empty_answer(client, igdb_answer):
    body = client.get("/api/v1/upcoming").json()
    assert body["count"] == 0 and body["groups"] == []


def test_today_param_is_clamped_to_a_day_of_utc(client, igdb_answer):
    igdb_answer.records = [record(1, "Tomorrow UTC", [release((2026, 12, 16))])]
    assert client.get("/api/v1/upcoming").json()["groups"][0]["games"][0]["released"] is False
    ahead = client.get("/api/v1/upcoming", params={"today": "2026-12-16"}).json()
    assert ahead["today"] == "2026-12-16" and ahead["from"] == "2026-12-02"
    assert ahead["groups"][0]["key"] == "out-now"
    far = client.get("/api/v1/upcoming", params={"today": "2030-01-01"}).json()
    assert far["today"] == "2026-12-16"


def test_hidden_and_removed_games_are_left_out(client, igdb_answer, session_factory):
    igdb_answer.records = [
        record(i, name, [release((2027, 3, i))]) for i, name in ((1, "Kept"), (2, "Hidden"), (3, "Removed"))
    ]
    client.get("/api/v1/upcoming")
    with session_factory() as db:
        user = db.scalars(select(Profile)).first()
        wishlist = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == user.id))
        db.add(BoardCard(profile_id=user.id, igdb_id=2, column_id=wishlist.id, position=1, hidden=True))
        db.add(DismissedGame(profile_id=user.id, igdb_id=3))
        db.commit()
    games = client.get("/api/v1/upcoming").json()["groups"][0]["games"]
    assert [g["title"] for g in games] == ["Kept"]
