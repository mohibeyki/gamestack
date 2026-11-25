# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""GET /upcoming: release windows, date precision, grouping, platforms, profile scoping."""

from datetime import date, datetime, timezone

import pytest

from app import upcoming
from app.models import BoardCard, BoardColumn, IGDBGame, Profile
from tests.test_mvp import client, session_factory  # noqa: F401  (fixtures)

TODAY = date(2026, 11, 24)


def ts(year, month, day):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    monkeypatch.setattr(upcoming, "today", lambda: TODAY)


def add_game(db, igdb_id, name, release, entries=None, platforms=None, cover=None):
    raw = {}
    if entries is not None:
        raw["release_dates"] = entries
    if platforms is not None:
        raw["platforms"] = platforms
    db.add(IGDBGame(igdb_id=igdb_id, name=name, release_date=release, raw_data=raw, cover_url=cover))
    db.flush()


def add_card(db, uid, column, igdb_id, position=1024):
    card = BoardCard(profile_id=uid, igdb_id=igdb_id, column_id=column.id, position=position)
    db.add(card)
    db.flush()
    return card


def profile(db, client, name="Me"):
    user = Profile(name=name, name_key=name.casefold())
    db.add(user)
    db.flush()
    wishlist = BoardColumn(profile_id=user.id, name="Wishlist", position=1024)
    owned = BoardColumn(profile_id=user.id, name="Owned", position=2048)
    db.add_all([wishlist, owned])
    db.flush()
    return user, wishlist, owned


def entry(when, fmt=0):
    return {"date": ts(*when), "date_format": fmt}


def test_empty_library_has_an_empty_response(client, session_factory):
    with session_factory() as db:
        user, *_ = profile(db, client)
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
    body = client.get("/api/v1/upcoming").json()
    assert body == {"today": "2026-11-24", "from": "2026-10-25", "count": 0, "groups": []}


def test_window_is_thirty_days_back_and_everything_ahead_across_statuses(client, session_factory):
    with session_factory() as db:
        user, wishlist, owned = profile(db, client)
        for igdb_id, name, release, column in [
            (1, "Long ago", date(2020, 1, 1), wishlist),
            (2, "Just outside", date(2026, 10, 24), wishlist),
            (3, "Edge of window", date(2026, 10, 25), owned),
            (4, "Today", date(2026, 11, 24), wishlist),
            (5, "Next year", date(2027, 3, 3), wishlist),
            (6, "No date", None, wishlist),
        ]:
            add_game(db, igdb_id, name, release)
            add_card(db, user.id, column, igdb_id)
        add_game(db, 7, "Not in library", date(2027, 1, 1))
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
    body = client.get("/api/v1/upcoming").json()
    titles = [g["title"] for group in body["groups"] for g in group["games"]]
    assert titles == ["Edge of window", "Today", "Next year"]
    assert body["count"] == 3
    assert [g["key"] for g in body["groups"]] == ["2026-10", "2026-11", "2027-03"]
    assert [g["label"] for g in body["groups"]] == ["October 2026", "November 2026", "March 2027"]
    first = body["groups"][0]["games"][0]
    assert first["status"] == "Owned" and first["released"] is True and first["date_precision"] == "day"
    assert first["release_date"] == "2026-10-25" and first["date_label"] == "Oct 25, 2026"
    assert body["groups"][1]["games"][0]["released"] is True  # releasing today counts as released
    assert body["groups"][2]["games"][0]["released"] is False


def test_card_and_cover_and_platform_fields(client, session_factory):
    with session_factory() as db:
        user, wishlist, _ = profile(db, client)
        add_game(
            db,
            1,
            "Hollow Knight: Silksong",
            date(2027, 2, 14),
            entries=[entry((2027, 2, 14))],
            platforms=[{"name": "PC (Microsoft Windows)", "abbreviation": "PC"}, {"name": "Nintendo Switch"}, {}],
            cover="https://img/x.jpg",
        )
        card = add_card(db, user.id, wishlist, 1)
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
        card_id, column_id = card.id, wishlist.id
    game = client.get("/api/v1/upcoming").json()["groups"][0]["games"][0]
    assert game == {
        "igdb_id": 1,
        "title": "Hollow Knight: Silksong",
        "cover_url": "https://img/x.jpg",
        "release_date": "2027-02-14",
        "date_precision": "day",
        "date_label": "Feb 14, 2027",
        "released": False,
        "platforms": ["PC", "Nintendo Switch"],
        "card_id": card_id,
        "column_id": column_id,
        "status": "Wishlist",
    }


def test_year_quarter_and_month_precision(client, session_factory):
    with session_factory() as db:
        user, wishlist, _ = profile(db, client)
        cases = [
            (1, "Year only", (2027, 12, 31), 2),
            (2, "Quarter", (2027, 6, 30), 4),
            (3, "Month", (2027, 4, 30), 1),
            (4, "Another April", (2027, 4, 2), 0),
            (5, "Dec day", (2027, 12, 5), 0),
        ]
        for igdb_id, name, when, fmt in cases:
            add_game(db, igdb_id, name, date(*when), entries=[entry(when, fmt)])
            add_card(db, user.id, wishlist, igdb_id, igdb_id * 1024)
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
    groups = client.get("/api/v1/upcoming").json()["groups"]
    assert [(g["key"], g["label"]) for g in groups] == [
        ("2027-04", "April 2027"),
        ("2027-Q2", "Q2 2027"),
        ("2027-12", "December 2027"),
        ("2027", "2027"),
    ]
    by_title = {g["title"]: g for group in groups for g in group["games"]}
    assert by_title["Year only"]["date_label"] == "2027" and by_title["Year only"]["date_precision"] == "year"
    assert by_title["Quarter"]["date_label"] == "Q2 2027" and by_title["Quarter"]["date_precision"] == "quarter"
    assert by_title["Month"]["date_label"] == "Apr 2027" and by_title["Month"]["date_precision"] == "month"
    assert [g["title"] for g in groups[0]["games"]] == ["Another April", "Month"]  # by date within the month


def test_the_earliest_entry_sets_the_precision_and_tbd_is_ignored(client, session_factory):
    with session_factory() as db:
        user, wishlist, _ = profile(db, client)
        add_game(
            db,
            1,
            "Staggered",
            date(2027, 3, 1),
            entries=[entry((2027, 9, 9)), entry((2027, 3, 1)), {"date": ts(2027, 1, 1), "date_format": 7}],
        )
        add_game(db, 2, "Only TBD", date(2027, 1, 1), entries=[{"date": ts(2027, 1, 1), "date_format": 7}])
        add_game(db, 3, "Legacy category", date(2027, 5, 31), entries=[{"date": ts(2027, 5, 31), "category": 2}])
        add_game(
            db, 4, "Format object", date(2027, 8, 31), entries=[{"date": ts(2027, 8, 31), "date_format": {"id": 5}}]
        )
        for igdb_id in (1, 2, 3, 4):
            add_card(db, user.id, wishlist, igdb_id, igdb_id * 1024)
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
    games = {g["title"]: g for group in client.get("/api/v1/upcoming").json()["groups"] for g in group["games"]}
    assert set(games) == {"Staggered", "Legacy category", "Format object"}
    assert games["Staggered"]["release_date"] == "2027-03-01" and games["Staggered"]["date_precision"] == "day"
    assert games["Legacy category"]["date_label"] == "2027"
    assert games["Format object"]["date_label"] == "Q3 2027"


def test_each_profile_only_sees_its_own_library(client, session_factory):
    with session_factory() as db:
        alice, wishlist_a, _ = profile(db, client, "Alice")
        bob, wishlist_b, _ = profile(db, client, "Bob")
        add_game(db, 1, "Alice's game", date(2027, 1, 1))
        add_game(db, 2, "Bob's game", date(2027, 1, 2))
        add_card(db, alice.id, wishlist_a, 1)
        add_card(db, bob.id, wishlist_b, 2)
        db.commit()
        alice_id, bob_id = alice.id, bob.id

    def titles(pid):
        body = client.get("/api/v1/upcoming", headers={"X-Gamestack-Profile": str(pid)}).json()
        return [g["title"] for group in body["groups"] for g in group["games"]]

    assert titles(alice_id) == ["Alice's game"] and titles(bob_id) == ["Bob's game"]


def test_a_profile_is_required(client):
    assert client.get("/api/v1/upcoming", headers={"X-Gamestack-Profile": ""}).status_code == 401


def test_today_param_sets_the_window_and_released_within_a_day_of_utc(client, session_factory):
    with session_factory() as db:
        user, wishlist, owned = profile(db, client)
        add_game(db, 1, "Tomorrow UTC", date(2026, 11, 25))
        add_card(db, user.id, wishlist, 1)
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
    plain = client.get("/api/v1/upcoming").json()
    assert plain["today"] == "2026-11-24" and plain["groups"][0]["games"][0]["released"] is False
    ahead = client.get("/api/v1/upcoming", params={"today": "2026-11-25"}).json()  # e.g. Auckland
    assert ahead["today"] == "2026-11-25" and ahead["from"] == "2026-10-26"
    assert ahead["groups"][0]["games"][0]["released"] is True
    behind = client.get("/api/v1/upcoming", params={"today": "2026-11-23"}).json()
    assert behind["today"] == "2026-11-23"


def test_today_param_is_validated_and_clamped_to_a_day_of_utc(client, session_factory):
    with session_factory() as db:
        user, _, _ = profile(db, client)
        db.commit()
        client.headers["X-Gamestack-Profile"] = str(user.id)
    assert client.get("/api/v1/upcoming", params={"today": "2030-01-01"}).json()["today"] == "2026-11-25"
    assert client.get("/api/v1/upcoming", params={"today": "2020-01-01"}).json()["today"] == "2026-11-23"
    assert client.get("/api/v1/upcoming", params={"today": "tomorrow"}).status_code == 422
