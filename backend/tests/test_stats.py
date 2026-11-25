# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""The Stats endpoint: computations, profile isolation and empty profiles."""

from datetime import date

from app.models import BoardCard, BoardColumn, IGDBGame, Profile, PSNLibraryItem, SteamLibraryItem
from tests.test_mvp import client, session_factory  # noqa: F401  (fixtures)

HEADER = "X-Gamestack-Profile"


def make_profile(db, name, statuses=("Backlog", "Finished")):
    profile = Profile(name=name, name_key=name.lower())
    db.add(profile)
    db.flush()
    columns = [BoardColumn(profile_id=profile.id, name=n, position=(i + 1) * 1024) for i, n in enumerate(statuses)]
    db.add_all(columns)
    db.flush()
    return profile, columns


def add_card(db, profile, column, igdb_id, name, **fields):
    if not db.get(IGDBGame, igdb_id):
        db.add(IGDBGame(igdb_id=igdb_id, name=name, slug=name.lower(), raw_data={}, cover_url=f"//cover/{igdb_id}"))
        db.flush()
    db.add(BoardCard(profile_id=profile.id, igdb_id=igdb_id, column_id=column.id, position=1024, **fields))


def test_empty_profile_has_zeroed_stats(client, session_factory):
    with session_factory() as db:
        profile, columns = make_profile(db, "Empty")
        db.commit()
    body = client.get("/api/v1/stats", headers={HEADER: str(profile.id)}).json()
    assert body["game_count"] == 0
    assert [c["count"] for c in body["column_counts"]] == [0, 0]
    assert body["playtime"] == {"total_minutes": 0, "steam_minutes": 0, "playstation_minutes": 0, "played_games": 0}
    assert body["ratings"]["average"] is None
    assert body["ratings"]["unrated"] == 0
    assert body["finished_by_year"] == [] and body["top_played"] == []
    assert body["finished_count"] == 0 and body["perfect_count"] == 0


def test_stats_are_computed_per_game_across_stores(client, session_factory):
    with session_factory() as db:
        profile, (backlog, done) = make_profile(db, "Me")
        add_card(db, profile, backlog, 1, "Alpha", user_rating=4)
        add_card(db, profile, backlog, 2, "Beta", user_rating=5, finish_date=date(2021, 5, 1))
        add_card(db, profile, done, 3, "Gamma", finish_date=date(2024, 1, 2))
        add_card(db, profile, done, 4, "Delta")  # finished by status alone, no date
        add_card(db, profile, backlog, 5, "Epsilon")
        db.add_all(
            [
                SteamLibraryItem(
                    profile_id=profile.id, app_id="a", source_title="Alpha", igdb_id=1, playtime_forever=120
                ),
                SteamLibraryItem(
                    profile_id=profile.id,
                    app_id="b",
                    source_title="Beta",
                    igdb_id=2,
                    playtime_forever=60,
                    achievements_earned=5,
                    achievements_total=5,
                ),
                # Alpha is in both stores: playtime is summed once per game, never duplicated.
                PSNLibraryItem(
                    profile_id=profile.id,
                    title_id="p1",
                    source_title="Alpha",
                    igdb_id=1,
                    playtime_forever=30,
                    image_url="https://psn/alpha.png",
                ),
                PSNLibraryItem(
                    profile_id=profile.id,
                    title_id="p3",
                    source_title="Gamma",
                    igdb_id=3,
                    playtime_forever=600,
                    platinum=True,
                ),
                # Matched to a game with no card (e.g. DLC): not part of the library.
                SteamLibraryItem(
                    profile_id=profile.id, app_id="z", source_title="Zed", igdb_id=None, playtime_forever=999
                ),
            ]
        )
        db.commit()
    body = client.get("/api/v1/stats", headers={HEADER: str(profile.id)}).json()
    assert body["game_count"] == 5
    assert [(c["name"], c["count"]) for c in body["column_counts"]] == [("Backlog", 3), ("Finished", 2)]
    assert body["playtime"] == {
        "total_minutes": 810,
        "steam_minutes": 180,
        "playstation_minutes": 630,
        "played_games": 3,
    }
    assert body["finished_count"] == 3  # Beta (date), Gamma (date + status), Delta (status)
    assert body["perfect_count"] == 2  # Beta 100% on Steam, Gamma platinum
    assert body["ratings"]["average"] == 4.5
    assert body["ratings"]["rated"] == 2 and body["ratings"]["unrated"] == 3
    assert {r["stars"]: r["count"] for r in body["ratings"]["distribution"]} == {1: 0, 2: 0, 3: 0, 4: 1, 5: 1}
    years = body["finished_by_year"]
    assert [y["year"] for y in years] == [2021, 2024]
    assert [y["count"] for y in years] == [1, 1]
    assert [(g["name"], g["minutes"]) for g in body["top_played"]] == [("Gamma", 600), ("Alpha", 150), ("Beta", 60)]
    assert body["top_played"][0]["igdb_id"] == 3


def test_top_played_is_limited_to_ten_and_falls_back_to_psn_art(client, session_factory):
    with session_factory() as db:
        profile, (backlog, _) = make_profile(db, "Many")
        for i in range(1, 13):
            add_card(db, profile, backlog, i, f"Game {i:02d}")
            db.add(
                SteamLibraryItem(profile_id=profile.id, app_id=str(i), source_title="x", igdb_id=i, playtime_forever=i)
            )
        db.get(IGDBGame, 12).cover_url = None
        db.add(
            PSNLibraryItem(
                profile_id=profile.id, title_id="p", source_title="x", igdb_id=12, image_url="https://psn/12.png"
            )
        )
        db.commit()
    top = client.get("/api/v1/stats", headers={HEADER: str(profile.id)}).json()["top_played"]
    assert len(top) == 10
    assert top[0]["name"] == "Game 12" and top[0]["cover_url"] == "https://psn/12.png"
    assert top[-1]["name"] == "Game 03"


def test_stats_never_include_another_profiles_data(client, session_factory):
    with session_factory() as db:
        mine, (backlog, _) = make_profile(db, "Mine")
        other, (their_backlog, _) = make_profile(db, "Other")
        add_card(db, mine, backlog, 1, "Mine game", user_rating=2)
        add_card(db, other, their_backlog, 1, "Mine game", user_rating=5, finish_date=date(2020, 1, 1))
        add_card(db, other, their_backlog, 2, "Theirs")
        db.add(SteamLibraryItem(profile_id=other.id, app_id="1", source_title="x", igdb_id=1, playtime_forever=500))
        db.add(PSNLibraryItem(profile_id=other.id, title_id="p", source_title="x", igdb_id=2, platinum=True))
        db.commit()
    body = client.get("/api/v1/stats", headers={HEADER: str(mine.id)}).json()
    assert body["game_count"] == 1
    assert body["playtime"]["total_minutes"] == 0 and body["top_played"] == []
    assert body["perfect_count"] == 0 and body["finished_count"] == 0 and body["finished_by_year"] == []
    assert body["ratings"]["average"] == 2.0
    assert [c["name"] for c in body["column_counts"]] == ["Backlog", "Finished"]


def test_stats_require_a_profile(client):
    assert client.get("/api/v1/stats").status_code == 401


def test_perfect_means_a_platinum_or_100_percent_on_any_store(client, session_factory):
    with session_factory() as db:
        profile, (backlog, _) = make_profile(db, "Perfect")
        for i, name in enumerate(["Plat", "Full", "Almost", "Steamed", "None"], 1):
            add_card(db, profile, backlog, i, name)
        db.add_all(
            [
                PSNLibraryItem(profile_id=profile.id, title_id="1", source_title="x", igdb_id=1, platinum=True),
                PSNLibraryItem(profile_id=profile.id, title_id="2", source_title="x", igdb_id=2, trophy_progress=100),
                PSNLibraryItem(profile_id=profile.id, title_id="3", source_title="x", igdb_id=3, trophy_progress=99),
                SteamLibraryItem(
                    profile_id=profile.id,
                    app_id="4",
                    source_title="x",
                    igdb_id=4,
                    achievements_earned=5,
                    achievements_total=5,
                ),
            ]
        )
        db.commit()
    headers = {HEADER: str(profile.id)}
    assert client.get("/api/v1/stats", headers=headers).json()["perfect_count"] == 3
    stores = {
        c["game"]["name"]: c["stores"]
        for col in client.get("/api/v1/board", headers=headers).json()["columns"]
        for c in col["cards"]
    }
    assert [s["perfect"] for s in stores["Plat"] + stores["Full"] + stores["Almost"] + stores["Steamed"]] == [
        True,
        True,
        False,
        True,
    ]
    assert stores["None"] == []


def test_finished_by_year_lists_only_years_with_data(client, session_factory):
    with session_factory() as db:
        profile, (backlog, _) = make_profile(db, "Typo")
        add_card(db, profile, backlog, 1, "Old", finish_date=date(2001, 1, 1))
        add_card(db, profile, backlog, 2, "Typo", finish_date=date(9999, 1, 1))
        add_card(db, profile, backlog, 3, "Typo too", finish_date=date(9999, 6, 1))
        db.commit()
    years = client.get("/api/v1/stats", headers={HEADER: str(profile.id)}).json()["finished_by_year"]
    assert years == [{"year": 2001, "count": 1}, {"year": 9999, "count": 2}]


def test_stores_by_game_can_be_limited_to_some_games(client, session_factory):
    from app import main

    with session_factory() as db:
        profile, (backlog, _) = make_profile(db, "Me")
        add_card(db, profile, backlog, 1, "Alpha")
        add_card(db, profile, backlog, 2, "Beta")
        db.add_all(
            [
                SteamLibraryItem(
                    profile_id=profile.id, app_id="a", source_title="Alpha", igdb_id=1, playtime_forever=5
                ),
                PSNLibraryItem(
                    profile_id=profile.id, title_id="p", source_title="Beta", igdb_id=2, raw_data={"owned": True}
                ),
            ]
        )
        db.commit()
        everything = main._stores_by_game(db, profile.id)
        assert set(everything) == {1, 2}
        only_beta = main._stores_by_game(db, profile.id, {2})
        assert set(only_beta) == {2} and only_beta[2][0]["owned"] is True  # PlayStation still reads raw_data
        assert main._stores_by_game(db, profile.id, set()) == {}
        steam_only = main._stores_by_game(db, profile.id, {1})
        assert steam_only[1][0]["playtime_forever"] == 5
