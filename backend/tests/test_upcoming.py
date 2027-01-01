from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select, update

from app import igdb, upcoming
from app.models import (
    BoardCard,
    BoardColumn,
    DismissedGame,
    IGDBGame,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
    utcnow,
)

TODAY = date(2026, 12, 15)
PC, PS5, PS4, XSX, SWITCH, SWITCH_2 = 6, 167, 48, 169, 130, 508


def ts(year, month, day):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


def release(when, platform=PC, fmt=0):
    return {"date": ts(*when), "date_format": fmt, "platform": platform}


def record(igdb_id, name, releases=None, platforms=(PC,), hypes=50, cover=True, game_status=None):
    return {
        "id": igdb_id,
        "name": name,
        "hypes": hypes,
        "game_type": 0,
        "game_status": game_status,
        "platforms": [{"id": p, "name": f"P{p}"} for p in platforms],
        "release_dates": releases or [],
        "cover": {"id": igdb_id, "url": f"//images.igdb.com/t_thumb/{igdb_id}.jpg"} if cover else None,
    }


@pytest.fixture
def igdb_answer(monkeypatch):
    class Answer:
        records: list = []
        queries: list = []
        endpoints: list = []

    answer = Answer()
    answer.records, answer.queries, answer.endpoints = [], [], []
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)
    monkeypatch.setattr(igdb, "is_configured", lambda: True)

    def has_date(game):
        return any(entry.get("date_format") != 7 for entry in game["release_dates"])

    def request(db, query, endpoint="games", ttl_hours=None, stale_ok=False):
        answer.queries.append(query)
        answer.endpoints.append(endpoint)
        if endpoint == "release_dates":
            return [{"game": game["id"]} for game in answer.records if has_date(game)] if "offset 0" in query else []
        if "where id = (" in query:
            wanted = {int(i) for i in query.split("where id = (")[1].split(")")[0].split(",")}
            return [game for game in answer.records if game["id"] in wanted]
        return [game for game in answer.records if not has_date(game)]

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
        record(2, "Not mine", [release((2027, 3, 2))]),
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
    assert games[1]["library"] is None
    detail = client.get("/api/v1/games/2")
    assert detail.status_code == 200 and detail.json()["card"] is None


def test_adding_a_listed_game_puts_it_on_the_wishlist(client, igdb_answer, session_factory):
    igdb_answer.records = [record(2, "Not mine", [release((2027, 3, 2))])]
    with session_factory() as db:
        make_profile(db)
        db.commit()
    client.get("/api/v1/upcoming")
    added = client.post("/api/v1/games", json={"igdb_id": 2})
    assert added.status_code == 201 and added.json()["column"]["name"] == "Wishlist"
    game = client.get("/api/v1/upcoming").json()["groups"][0]["games"][0]
    assert game["library"]["status"] == "Wishlist"


def test_the_queries_ask_release_dates_for_notable_main_games_on_the_major_platforms(client, igdb_answer):
    client.get("/api/v1/upcoming")
    assert igdb_answer.endpoints == ["release_dates", "release_dates", "games"]
    dated, lookback, undated = igdb_answer.queries
    platforms = "platform = (6,48,49,130,167,169,508)"
    for query in (dated, lookback):
        assert platforms in query and "game.game_type = (0,8,9)" in query
        assert f"game.hypes >= {igdb.DATED_HYPES_MIN}" in query
        assert query.startswith("fields game,date,date_format,platform;")
        assert "sort date asc; limit 500; offset 0;" in query
    assert f"date >= {ts(2026, 11, 30)} & date < {ts(2029, 1, 1)} & {platforms} & date_format != 7" in dated
    assert (
        f"date >= {ts(2025, 11, 30)} & date < {ts(2026, 11, 30)} & {platforms} & date_format = (1,2,3,4,5,6)"
        in lookback
    )
    assert "game_type = (0,8,9)" in undated and "cover != null" in undated and "first_release_date = null" in undated
    assert f"hypes >= {igdb.UNDATED_HYPES_MIN}" in undated and "platforms = (6,48,49,130,167,169,508)" in undated


def test_a_full_page_of_release_dates_asks_for_the_next_page(client, igdb_answer, monkeypatch):
    monkeypatch.setattr(igdb, "RELEASES_PAGE_SIZE", 2)
    games = [record(i, f"G{i}", [release((2027, 3, i))]) for i in (1, 2, 3)]
    pages = {0: [{"game": 1}, {"game": 2}], 2: [{"game": 3}]}

    def request(db, query, endpoint="games", ttl_hours=None, stale_ok=False):
        igdb_answer.queries.append(query)
        if endpoint == "games" and "where id = (1,2,3)" in query:
            return games
        if endpoint != "release_dates" or "date_format != 7" not in query:
            return []
        return pages[int(query.rsplit("offset ", 1)[1].rstrip(";"))]

    monkeypatch.setattr(igdb, "_request", request)
    assert client.get("/api/v1/upcoming").json()["count"] == 3
    assert sum("date_format != 7" in query for query in igdb_answer.queries) == 2


def test_the_query_text_stays_the_same_through_the_week(client, igdb_answer, monkeypatch):
    client.get("/api/v1/upcoming")
    first_day = list(igdb_answer.queries)
    monkeypatch.setattr(upcoming, "today", lambda: date(2026, 12, 18))
    client.get("/api/v1/upcoming")
    assert igdb_answer.queries[3:] == first_day
    monkeypatch.setattr(upcoming, "today", lambda: date(2026, 12, 28))
    client.get("/api/v1/upcoming")
    assert igdb_answer.queries[6:] != first_day


def test_games_below_the_bar_and_cancelled_or_rumored_games_are_left_out(client, igdb_answer):
    igdb_answer.records = [
        record(1, "Listed", [release((2027, 3, 1))]),
        record(2, "Unhyped", [release((2027, 3, 1))], hypes=3),
        record(3, "Cancelled", [release((2027, 3, 1))], game_status=6),
        record(4, "Rumored", [release((2027, 3, 1))], game_status={"id": 7}),
        record(5, "Early access", [release((2027, 3, 1))], game_status=4),
        record(6, "No cover", [release((2027, 3, 1))], cover=False),
        record(7, "Cancelled and undated", [], hypes=90, game_status=6),
        record(8, "Undated", [], hypes=90),
        {**record(9, "A DLC", [release((2027, 3, 1))]), "game_type": 1},
    ]
    names = [g["title"] for group in client.get("/api/v1/upcoming").json()["groups"] for g in group["games"]]
    assert sorted(names) == ["Early access", "Listed", "Undated"]


def test_igdb_answers_are_cached_for_hours(client, monkeypatch, settings_env):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    monkeypatch.setattr(igdb, "_token_cache", {"id": ("token", 10**12)})
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["content"])
        hades = record(1, "Hades II", [release((2027, 3, 1))])
        if url.endswith("/release_dates"):
            rows = [{"game": 1}] if "date_format != 7" in kwargs["content"] else []
        else:
            rows = [hades] if "where id = (1)" in kwargs["content"] else []
        return httpx.Response(200, json=rows, request=httpx.Request("POST", url))

    monkeypatch.setattr(igdb.httpx, "post", post)
    first = client.get("/api/v1/upcoming").json()
    assert len(calls) == 4 and first["count"] == 1
    assert client.get("/api/v1/upcoming").json() == first
    assert len(calls) == 4

    age_cache(hours=igdb.UPCOMING_TTL_HOURS + 1)
    assert client.get("/api/v1/upcoming").json() == first
    assert len(calls) == 4


def age_cache(hours):
    from app.database import SessionLocal
    from app.models import IGDBQueryCache

    with SessionLocal() as db:
        for row in db.query(IGDBQueryCache):
            row.fetched_at = row.fetched_at - timedelta(hours=hours)
        db.commit()


@pytest.fixture
def counted_igdb(monkeypatch, settings_env):
    settings_env(igdb_client_id="id", igdb_client_secret="secret", cron_secret="s3cret-s3cret-s3cret")
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    monkeypatch.setattr(igdb, "_token_cache", {"id": ("token", 10**12)})
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["content"])
        hades = record(1, "Hades II", [release((2027, 3, 1))])
        if url.endswith("/release_dates"):
            rows = [{"game": 1}] if "date_format != 7" in kwargs["content"] else []
        else:
            rows = [hades] if "where id = (1)" in kwargs["content"] else []
        return httpx.Response(200, json=rows, request=httpx.Request("POST", url))

    monkeypatch.setattr(igdb.httpx, "post", post)
    return calls


REFRESH = "/api/v1/internal/refresh-upcoming"
BEARER = {"Authorization": "Bearer s3cret-s3cret-s3cret"}


def test_the_refresh_needs_the_secret(client, monkeypatch, settings_env):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    assert client.post(REFRESH, headers=BEARER).status_code == 503
    settings_env(cron_secret="s3cret-s3cret-s3cret")
    assert client.post(REFRESH).status_code == 401
    assert client.post(REFRESH, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post(REFRESH, headers={"Authorization": "s3cret-s3cret-s3cret"}).status_code == 401


def test_the_refresh_is_open_to_the_scheduler_when_sign_in_is_on(client, counted_igdb, settings_env):
    settings_env(gamestack_auth="accounts", gamestack_public_origin="http://localhost:5173")
    assert client.post(REFRESH).status_code == 401
    assert client.post(REFRESH, headers=BEARER).status_code == 200


def test_the_refresh_asks_igdb_again_and_the_next_request_is_served_from_the_cache(client, counted_igdb):
    first = client.get("/api/v1/upcoming").json()
    assert len(counted_igdb) == 4
    age_cache(hours=igdb.UPCOMING_TTL_HOURS + 1)
    body = client.post(REFRESH, headers=BEARER).json()
    assert body["windows"] == 1 and body["games"] == 1
    assert len(counted_igdb) == 8
    assert client.get("/api/v1/upcoming").json() == first
    assert len(counted_igdb) == 8


def test_the_refresh_warms_tomorrows_window_when_it_differs(client, counted_igdb, monkeypatch):
    monkeypatch.setattr(upcoming, "today", lambda: date(2026, 12, 21))
    assert client.post(REFRESH, headers=BEARER).json()["windows"] == 2
    assert len(counted_igdb) == 8
    monkeypatch.setattr(upcoming, "today", lambda: date(2026, 12, 22))
    calls_before = len(counted_igdb)
    assert client.get("/api/v1/upcoming").status_code == 200
    assert len(counted_igdb) == calls_before


def test_a_failed_refresh_keeps_the_old_answer(client, counted_igdb, monkeypatch):
    first = client.get("/api/v1/upcoming").json()
    age_cache(hours=40)
    monkeypatch.setattr(
        igdb.httpx, "post", lambda url, **kwargs: httpx.Response(400, request=httpx.Request("POST", url))
    )
    assert client.post(REFRESH, headers=BEARER).status_code == 502
    assert client.get("/api/v1/upcoming").json() == first


def test_an_answer_older_than_48_hours_is_fetched_again(client, counted_igdb):
    client.get("/api/v1/upcoming")
    fetched = len(counted_igdb)
    age_cache(hours=40)
    client.get("/api/v1/upcoming")
    assert len(counted_igdb) == fetched
    age_cache(hours=100)
    client.get("/api/v1/upcoming")
    assert len(counted_igdb) > fetched


def test_an_igdb_failure_serves_an_answer_older_than_48_hours(client, counted_igdb, monkeypatch):
    first = client.get("/api/v1/upcoming").json()
    age_cache(hours=100)
    monkeypatch.setattr(
        igdb.httpx, "post", lambda url, **kwargs: httpx.Response(400, request=httpx.Request("POST", url))
    )
    assert client.get("/api/v1/upcoming").json() == first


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


def library_game(db, igdb_id, name, releases, platforms=(PC,), hypes=3, fetched_at=None):
    stored = record(igdb_id, name, releases, platforms, hypes=hypes)
    db.add(
        IGDBGame(
            igdb_id=igdb_id,
            name=name,
            release_date=min((date.fromtimestamp(r["date"]) for r in releases), default=None),
            raw_data=stored,
            **({"fetched_at": fetched_at} if fetched_at else {}),
        )
    )
    return stored


def test_library_games_show_even_when_igdb_does_not_rank_them(client, igdb_answer, session_factory):
    igdb_answer.records = [record(2, "Ranked and owned", [release((2027, 1, 9))])]
    with session_factory() as db:
        user, wishlist, owned = make_profile(db)
        library_game(db, 1, "Wishlisted, little hype", [release((2027, 1, 5))])
        library_game(db, 2, "Ranked and owned", [release((2027, 1, 9))])
        library_game(db, 3, "Other platform", [release((2027, 1, 6), SWITCH)], platforms=(SWITCH,))
        library_game(db, 4, "Hidden", [release((2027, 1, 7))])
        library_game(db, 5, "Not mine", [release((2027, 1, 8))])
        db.flush()
        for igdb_id in (1, 2, 3):
            db.add(BoardCard(profile_id=user.id, igdb_id=igdb_id, column_id=wishlist.id, position=igdb_id))
        db.add(BoardCard(profile_id=user.id, igdb_id=4, column_id=wishlist.id, position=4, hidden=True))
        db.commit()
    body = client.get("/api/v1/upcoming", params={"platforms": "pc"}).json()
    games = [g for group in body["groups"] for g in group["games"]]
    assert [g["title"] for g in games] == ["Wishlisted, little hype", "Ranked and owned"]
    assert all(g["library"]["status"] == "Wishlist" for g in games) and body["count"] == 2
    everything = client.get("/api/v1/upcoming").json()
    assert sorted(g["title"] for group in everything["groups"] for g in group["games"]) == [
        "Other platform",
        "Ranked and owned",
        "Wishlisted, little hype",
    ]


def precise_titles(client, today, records, igdb_answer, monkeypatch):
    monkeypatch.setattr(upcoming, "today", lambda: today)
    igdb_answer.records = records
    return titles_by_group(client.get("/api/v1/upcoming").json())


def test_a_year_is_not_an_exact_day(client, igdb_answer, monkeypatch):
    year = record(1, "Year", [release((2026, 12, 31), fmt=2)])
    body = None
    for today, key in ((date(2026, 12, 15), "later-this-year"), (date(2026, 12, 31), "later-this-year")):
        monkeypatch.setattr(upcoming, "today", lambda today=today: today)
        igdb_answer.records = [year]
        body = client.get("/api/v1/upcoming", params={"today": today.isoformat()}).json()
        game = body["groups"][0]["games"][0]
        assert body["groups"][0]["key"] == key and game["released"] is False and game["date_label"] == "2026"
    assert game["date_precision"] == "year"


def test_an_imprecise_period_that_is_over_becomes_tba_instead_of_vanishing(client, igdb_answer, monkeypatch):
    records = [
        record(1, "Year", [release((2026, 12, 31), fmt=2)]),
        record(2, "Month", [release((2026, 12, 31), fmt=1)]),
        record(3, "Quarter", [release((2026, 12, 31), fmt=6)]),
        record(4, "Year with a later day", [release((2026, 12, 31), PC, fmt=2), release((2027, 1, 20), PC)]),
        record(5, "Last day", [release((2026, 12, 31))]),
    ]
    assert precise_titles(client, date(2026, 12, 31), records, igdb_answer, monkeypatch) == {
        "out-now": ["Last day"],
        "this-month": ["Month", "Quarter"],
        "later-this-year": ["Year", "Year with a later day"],
    }
    after = precise_titles(client, date(2027, 1, 1), records, igdb_answer, monkeypatch)
    assert after == {
        "out-now": ["Last day"],
        "this-month": ["Year with a later day"],
        "tba": ["Month", "Quarter", "Year"],
    }
    tba = next(g for g in client.get("/api/v1/upcoming").json()["groups"] if g["key"] == "tba")["games"][0]
    assert tba["release_date"] is None and tba["date_precision"] == "tba" and tba["released"] is False


def test_imprecise_periods_are_grouped_by_their_span(client, igdb_answer, monkeypatch):
    records = [
        record(1, "Q4 2026", [release((2026, 12, 31), fmt=6)]),
        record(2, "Q1 2027", [release((2027, 3, 31), fmt=3)]),
        record(3, "Q2 2027", [release((2027, 6, 30), fmt=4)]),
        record(4, "Dec 2026", [release((2026, 12, 31), fmt=1)]),
        record(5, "Feb 2027", [release((2027, 2, 28), fmt=1)]),
        record(6, "2027", [release((2027, 12, 31), fmt=2)]),
        record(7, "2026", [release((2026, 12, 31), fmt=2)]),
    ]
    assert precise_titles(client, date(2026, 12, 15), records, igdb_answer, monkeypatch) == {
        "this-month": ["Dec 2026", "Q4 2026"],
        "later-this-year": ["2026"],
        "next-3-months": ["Feb 2027", "Q1 2027"],
        "next-year-and-later": ["Q2 2027", "2027"],
    }
    in_spring = precise_titles(client, date(2026, 5, 10), records[:1] + records[6:], igdb_answer, monkeypatch)
    assert in_spring == {"later-this-year": ["2026", "Q4 2026"]}


def test_stored_catalog_rows_older_than_a_day_are_refreshed(client, igdb_answer, session_factory):
    fresh = datetime.now(timezone.utc)
    old = fresh - timedelta(days=5)
    igdb_answer.records = [
        record(1, "Old row", [release((2027, 3, 1))]),
        record(2, "Fresh row", [release((2027, 3, 1))]),
        record(3, "New row", [release((2027, 3, 1))]),
    ]
    with session_factory() as db:
        make_profile(db)
        for igdb_id, when in ((1, old), (2, fresh)):
            db.add(IGDBGame(igdb_id=igdb_id, name="Stale name", raw_data={}, fetched_at=when))
        db.commit()
    client.get("/api/v1/upcoming")
    with session_factory() as db:
        rows = {row.igdb_id: row for row in db.scalars(select(IGDBGame))}
    assert rows[1].name == "Old row" and rows[1].fetched_at > fresh - timedelta(minutes=1)
    assert rows[2].name == "Stale name"
    assert rows[3].name == "New row"


def test_a_full_set_of_release_date_pages_is_logged_as_cut(client, igdb_answer, monkeypatch, caplog):
    monkeypatch.setattr(igdb, "RELEASES_PAGE_SIZE", 1)
    monkeypatch.setattr(igdb, "RELEASES_MAX_PAGES", 2)
    igdb_answer.records = []
    monkeypatch.setattr(
        igdb,
        "_request",
        lambda db, query, endpoint="games", **_: [{"game": 1}] if endpoint == "release_dates" else [],
    )
    client.get("/api/v1/upcoming")
    assert "release dates were cut" in caplog.text


def test_a_rejected_igdb_token_is_replaced_and_the_request_retried(client, monkeypatch, settings_env, session_factory):
    settings_env(igdb_client_id="id", igdb_client_secret="secret")
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    monkeypatch.setattr(igdb, "_token_cache", {"id": ("revoked", 10**12)})
    used = []

    def post(url, **kwargs):
        if "token" in url:
            return httpx.Response(
                200, json={"access_token": "fresh", "expires_in": 3600}, request=httpx.Request("POST", url)
            )
        used.append(kwargs["headers"]["Authorization"])
        status = 401 if used[-1] == "Bearer revoked" else 200
        return httpx.Response(status, json=[], request=httpx.Request("POST", url))

    monkeypatch.setattr(igdb.httpx, "post", post)
    with session_factory() as db:
        assert igdb._request(db, "fields id;") == []
    assert used == ["Bearer revoked", "Bearer fresh"]


def test_the_refresh_reads_new_release_dates_of_library_games(client, igdb_answer, session_factory, settings_env):
    settings_env(igdb_client_id="id", igdb_client_secret="secret", cron_secret="s3cret-s3cret-s3cret")
    with session_factory() as db:
        user, wishlist, _ = make_profile(db)
        library_game(db, 1, "No date yet", [])
        library_game(db, 2, "Came out long ago", [release((2020, 1, 1))])
        library_game(db, 3, "Gone from IGDB", [])
        library_game(db, 4, "Not on a board", [])
        library_game(db, 5, "Quarter passed", [release((2026, 9, 30), fmt=5)])
        library_game(db, 6, "Year long passed", [release((2024, 12, 31), fmt=2)])
        db.flush()
        for igdb_id in (1, 2, 3, 5, 6):
            db.add(BoardCard(profile_id=user.id, igdb_id=igdb_id, column_id=wishlist.id, position=igdb_id))
        db.execute(update(IGDBGame).values(fetched_at=utcnow() - timedelta(days=2)))
        db.commit()
    igdb_answer.records = [record(1, "No date yet", [release((2027, 1, 5))], hypes=0)]
    assert client.post(REFRESH, headers=BEARER).json()["library_games"] == 3
    with session_factory() as db:
        assert db.get(IGDBGame, 1).release_date == date(2027, 1, 5)
    assert client.post(REFRESH, headers=BEARER).json()["library_games"] == 0


def test_a_new_port_of_an_old_library_game_is_listed_for_its_platform(client, igdb_answer, session_factory):
    with session_factory() as db:
        user, wishlist, _ = make_profile(db)
        releases = [release((2019, 3, 1)), release((2027, 2, 10), PS5)]
        library_game(db, 1, "Old game, new port", releases, platforms=(PC, PS5))
        db.flush()
        db.add(BoardCard(profile_id=user.id, igdb_id=1, column_id=wishlist.id, position=1))
        db.commit()
    body = client.get("/api/v1/upcoming", params={"platforms": "ps5"}).json()
    assert titles_by_group(body) == {"next-3-months": ["Old game, new port"]}
    assert client.get("/api/v1/upcoming", params={"platforms": "pc"}).json()["count"] == 0


def test_a_400_from_igdb_is_a_rejected_query(client, counted_igdb, monkeypatch, session_factory):
    monkeypatch.setattr(igdb.httpx, "post", lambda url, **_: httpx.Response(400, request=httpx.Request("POST", url)))
    with session_factory() as db, pytest.raises(igdb.IGDBRejected):
        igdb.search_games(db, "anything")
