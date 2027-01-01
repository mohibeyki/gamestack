from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import upcoming
from app.models import (
    BoardCard,
    BoardColumn,
    GOGLibraryItem,
    IGDBGame,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
    utcnow,
)
from app.play_next import Achievements, Game, Planner
from tests.helpers import ach, add_card, make_profile, put

TODAY = date(2026, 12, 20)


def ago(days, today=TODAY):
    return datetime.combine(today - timedelta(days=days), datetime.min.time(), tzinfo=timezone.utc)


def game(igdb_id, **fields):
    fields.setdefault("name", f"Game {igdb_id}")
    fields.setdefault("stores", ("steam",))
    fields.setdefault("minutes", 0)
    return Game(igdb_id=igdb_id, **fields)


def rounds(games, today=TODAY, **filters):
    planner = Planner(games, today, 1, **filters)
    out = []
    for number in range(51):
        picks, has_more = planner.round_picks(number)
        out.append([(method, pick, planner.reason(method, pick)) for method, pick in picks])
        if not has_more:
            return out
    return out


def suggested(games, **filters):
    return {pick.igdb_id for picks in rounds(games, **filters) for _, pick, _ in picks}


def reasons(games, **filters):
    return {(method, pick.igdb_id): reason for picks in rounds(games, **filters) for method, pick, reason in picks}


LEFT_OUT = {
    "wishlist": {"status_name": "Wishlist"},
    "playing": {"status_name": "Playing"},
    "up next": {"up_next": True},
    "played this week": {"minutes": 600, "last_played": ago(13)},
    "gave up": {"status_name": "Gave up"},
    "not interested": {"status_name": "Not gonna bother"},
    "endless": {"target": "endless"},
    "perfect": {"perfect": True},
    "rated low": {"user_rating": 2},
    "set aside": {"snoozed_until": TODAY + timedelta(days=1)},
    "not out": {"release_date": TODAY + timedelta(days=1)},
    "cancelled": {"game_status": 6},
    "multiplayer only": {"modes": frozenset({2})},
}


@pytest.mark.parametrize("fields", LEFT_OUT.values(), ids=LEFT_OUT.keys())
def test_game_that_home_shows_or_the_person_refused_is_not_suggested(fields):
    assert suggested([game(1), game(2, **fields)]) == {1}


def test_store_and_time_filters_drop_games_that_do_not_fit():
    games = [
        game(1, main_hours=4.0),
        game(2, main_hours=30.0),
        game(3),
        game(4, main_hours=4.0, stores=("psn",)),
    ]
    assert suggested(games, max_hours=5) == {1, 4}
    assert suggested(games, max_hours=5, store="psn") == {4}


def part(igdb_id, year, **fields):
    return game(igdb_id, series=frozenset({7}), release_date=date(year, 1, 1), **fields)


def test_series_offers_the_next_part_and_holds_back_the_later_one():
    found = reasons([part(1, 2001, status_name="Finished"), part(2, 2002), part(3, 2003)])
    assert found == {
        ("series", 2): "You finished Game 1. This is the next one you own in the series.",
    }


def test_a_tried_tech_demo_does_not_hide_the_next_part():
    story = part(1, 2004, minutes=810, main_hours=15.0, status_name="Finished")
    demo = part(2, 2005, minutes=18, main_hours=0.4)
    offered = reasons([story, demo, part(3, 2006)])
    assert ("series", 3) in offered
    assert "Game 1" in offered["series", 3]


@pytest.mark.parametrize("fields", [{"modes": frozenset({2})}, {"target": "endless"}], ids=["multiplayer", "endless"])
def test_series_does_not_go_back_from_a_newer_part_the_person_played_a_lot(fields):
    played = part(3, 2006, minutes=12000, user_rating=5, **fields)
    offered = reasons([part(1, 2004, status_name="Finished"), part(2, 2005), played, part(4, 2008)])
    assert "Game 3" in offered["series", 4]
    assert ("series", 2) not in offered


def test_series_does_not_send_a_person_back():
    games = [part(1, 2001), part(4, 2004, status_name="Finished"), part(5, 2005)]
    assert ("series", 5) in reasons(games)
    assert ("series", 1) not in reasons(games)


@pytest.mark.parametrize("first", [{"status_name": "Wishlist"}, {"status_name": "Gave up"}, {"game_status": 6}])
def test_series_part_that_cannot_be_played_does_not_block_the_next_one(first):
    assert 2 in suggested([part(1, 2001, **first), part(2, 2002)])


def test_series_remaster_of_a_finished_part_does_not_block_the_next_one():
    games = [
        part(1, 2001, status_name="Finished", editions=frozenset({2})),
        part(2, 2002),
        part(3, 2003),
    ]
    assert suggested(games) == {3}


def test_other_edition_of_a_finished_game_is_not_offered_but_a_remake_is():
    finished = game(1, status_name="Finished", editions=frozenset({2, 3}))
    assert suggested([finished, game(2), game(3, game_type=8)]) == {3}


def test_taste_names_the_games_it_is_like():
    liked = {"genres": frozenset({12}), "themes": frozenset({17}), "keywords": frozenset({1, 2})}
    disliked = {"genres": frozenset({14}), "keywords": frozenset({3, 4})}
    games = [
        game(1, name="Skyrim", status_name="Finished", **liked),
        game(2, name="Witcher", user_rating=5, **liked),
        game(3, name="Fifa", status_name="Gave up", **disliked),
        game(4, **liked),
        game(5, **disliked),
        *(game(i, genres=frozenset({9})) for i in range(6, 20)),
    ]
    found = reasons(games)
    assert found["taste", 4] == "You rated Witcher 5 of 5 and finished Skyrim. This is similar: role-playing, fantasy."
    assert ("taste", 5) not in found
    both_finished = [
        game(1, name="Skyrim", status_name="Finished", **liked),
        game(2, status_name="Finished", **liked),
        *games[2:],
    ]
    assert reasons(both_finished)["taste", 4].startswith("You finished Skyrim and Game 2. ")


def test_unknown_playtime_is_never_called_not_started_or_zero():
    games = [
        game(1, minutes=None, total_rating=90.0, rating_count=1500),
        game(2, minutes=None, last_played=ago(90)),
    ]
    unplayed = game(3, minutes=0, total_rating=90.0, rating_count=1500)
    found = reasons(games)
    assert found["gem", 1] == "IGDB players and critics rate it 90 of 100 (1,500 ratings)."
    assert reasons([unplayed])["gem", 3].endswith("You have not started it.")
    assert found["resume", 2] == "You started it. Last played 3 months ago."
    assert not [text for text in found.values() if "0 h" in text.split()]


def test_almost_done_depends_on_how_hard_the_last_achievement_is():
    def locked(rarity):
        return game(1, minutes=600, any_earned=True, achievements=Achievements(9, 10, locked_rarity=rarity))

    assert reasons([locked(2.0)])["almost_done", 1] == "9 of 10 achievements earned. 1 left."
    assert ("almost_done", 1) not in reasons([locked(1.0)])
    story = game(2, minutes=16 * 60, main_hours=20.0, last_played=ago(80))
    assert reasons([story])["almost_done", 2] == "You played 16 h of about 20 h. About 4 h left."


def test_without_playtime_only_rating_length_and_chance_remain():
    games = [game(i, minutes=None, total_rating=85.0, rating_count=100, main_hours=5.0) for i in range(1, 10)]
    assert {method for method, _ in reasons(games)} == {"gem", "short", "wild"}
    assert rounds([]) == [[]]


@pytest.mark.parametrize("last_played", [None, ago(91)], ids=["unknown", "old"])
def test_game_played_near_the_end_long_ago_counts_as_finished(last_played):
    played = {"minutes": 18 * 60, "main_hours": 20.0, "last_played": last_played}
    assert not [m for m, _ in reasons([game(1, **played)]) if m in ("almost_done", "resume")]
    assert ("resume", 1) in reasons([game(1, user_rating=4, **played)])


@pytest.mark.parametrize(
    "fields", [{"modes": frozenset({2})}, {"target": "endless"}, {"total_rating": 40.0, "rating_count": 900}]
)
def test_series_part_that_is_never_offered_does_not_block_the_next_one(fields):
    games = [part(1, 2001, status_name="Finished"), part(2, 2002, **fields), part(3, 2003)]
    assert ("series", 3) in reasons(games)


@pytest.mark.parametrize("fields", [{"user_rating": 5}, {"user_rating": 3}, {"minutes": 54, "main_hours": 1.0}])
def test_game_the_person_played_is_not_offered_to_start(fields):
    assert 2 not in suggested([game(1), game(2, total_rating=90.0, rating_count=900, **fields)])


@pytest.mark.parametrize("game_type", [3, 9, 11], ids=["bundle", "remaster", "port"])
def test_reissue_is_not_the_next_part(game_type):
    games = [part(1, 2001, status_name="Finished"), part(2, 2002, game_type=game_type)]
    assert ("series", 2) not in reasons(games)


def test_a_part_of_a_started_bundle_is_not_offered_as_new():
    bundle = game(1, minutes=660, last_played=ago(400))
    part_of_it = game(2, editions=frozenset({1}))
    assert suggested([bundle, part_of_it, game(3)]) == {1, 3}


def test_a_tech_demo_is_not_offered():
    assert suggested([game(1, main_hours=0.4), game(2, main_hours=1.0)]) == {2}


def test_not_started_is_not_said_when_a_store_has_no_playtime():
    owned_twice = game(1, unreported_playtime=True, total_rating=90.0, rating_count=1500)
    assert reasons([owned_twice])["gem", 1] == "IGDB players and critics rate it 90 of 100 (1,500 ratings)."


def test_minutes_booked_late_are_not_called_recent():
    rpg, puzzle = frozenset({12}), frozenset({9})
    old = game(1, minutes=600, recent_minutes=600, genres=rpg, last_played=ago(60))
    assert not [m for m, _ in reasons([old, game(2, genres=puzzle)]) if m == "change"]


def test_games_that_score_alike_take_turns_by_day():
    games = [game(i, total_rating=90.0, rating_count=900) for i in range(1, 6)]
    picked = []
    for day in range(5):
        picks, _ = Planner(games, TODAY + timedelta(days=day), 1).round_picks(0)
        picked.append(next(pick.igdb_id for method, pick in picks if method == "gem"))
    assert sorted(picked) == [1, 2, 3, 4, 5]


def homes(games, days=56):
    return [[pick.igdb_id for _, pick, _ in rounds(games, today=TODAY + timedelta(days=d))[0]][:3] for d in range(days)]


def test_home_shows_a_game_on_at_most_three_days_in_a_week_and_not_two_days_running():
    started = game(1, minutes=2400, main_hours=100.0, last_played=ago(20))
    others = [game(i, main_hours=4.0 if i < 14 else 40.0, total_rating=90, rating_count=900) for i in range(2, 26)]
    done = part(30, 2001, status_name="Finished")
    sequel = part(31, 2004, total_rating=90, rating_count=900)
    shown = homes([started, done, sequel, *others])
    assert all(len(day) == 3 for day in shown)
    assert max(sum(1 in day for day in shown[i : i + 7]) for i in range(50)) <= 3
    assert sum(len(set(a) & set(b)) for a, b in zip(shown, shown[1:], strict=False)) <= 8


def test_not_now_today_does_not_rewrite_what_home_showed_before():
    games = [game(i, total_rating=90, rating_count=900, main_hours=4.0) for i in range(1, 7)]
    planner = Planner(games, TODAY, 1)
    first = planner.round_picks(0)[0][0][1].igdb_id
    games[first - 1] = game(
        first, total_rating=90, rating_count=900, main_hours=4.0, snoozed_until=TODAY + timedelta(days=30)
    )
    yesterday = TODAY - timedelta(days=1)
    assert Planner(games, TODAY, 1)._picks_of(yesterday, 0)[0] == planner._picks_of(yesterday, 0)[0]
    assert first not in suggested(games)


def test_a_small_library_still_fills_home_the_same_way_all_day():
    games = [game(1), game(2)]
    assert [sorted(day) for day in homes(games, days=3)] == [[1, 2]] * 3
    assert rounds(games) == rounds(games)


def big_library():
    games = [
        game(i, genres=frozenset({i % 5 + 2}), main_hours=float(i % 12 + 2), total_rating=85.0, rating_count=100)
        for i in range(1, 60)
    ]
    games += [game(100 + i, minutes=300, main_hours=20.0, last_played=ago(40 + i)) for i in range(8)]
    return games


def test_same_day_gives_the_same_games_and_rounds_never_repeat_one():
    first, second = rounds(big_library()), rounds(big_library())
    ids = [[pick.igdb_id for _, pick, _ in picks] for picks in first]
    assert ids == [[pick.igdb_id for _, pick, _ in picks] for picks in second]
    flat = [igdb_id for picks in ids for igdb_id in picks]
    assert len(flat) == len(set(flat))
    assert all(len(picks) <= 6 for picks in ids)
    assert [method for method, _, _ in first[0]][-1] == "wild"
    later = rounds(big_library(), today=TODAY + timedelta(days=1))
    assert [pick.igdb_id for _, pick, _ in later[0]] != ids[0]


def options(client, **params):
    return client.get("/api/v1/play-next", params=params).json()["options"]


def offered(client, **params):
    found, number = {}, 0
    while True:
        body = client.get("/api/v1/play-next", params={**params, "round": number}).json()
        found.update({option["name"]: option for option in body["options"]})
        if not body["has_more"]:
            return found
        number += 1


def library(factory, client, names=("Alpha", "Beta", "Gamma")):
    client.get("/api/v1/board")
    with factory() as db:
        column = db.scalar(select(BoardColumn).where(BoardColumn.name == "Owned"))
        profile_id = column.profile_id
        for number, name in enumerate(names, 101):
            add_card(db, db.get(Profile, profile_id), column, number, name)
        db.commit()
    return profile_id


def card(db, igdb_id):
    return db.scalar(select(BoardCard).where(BoardCard.igdb_id == igdb_id))


def test_endpoint_adds_playtime_over_stores_and_drops_hidden_and_removed_games(client, session_factory):
    profile_id = library(session_factory, client, ("Alpha", "Beta", "Gamma", "Delta"))
    with session_factory() as db:
        db.get(IGDBGame, 101).ttb_normally = 36000
        db.get(IGDBGame, 101).raw_data = ["not", "an", "object"]
        when = utcnow() - timedelta(days=60)
        for app_id, minutes in (("1", 60), ("2", 120)):
            db.add(
                SteamLibraryItem(
                    profile_id=profile_id,
                    app_id=app_id,
                    source_title="Alpha",
                    igdb_id=101,
                    playtime_forever=minutes,
                    last_played_at=when,
                )
            )
        db.add(GOGLibraryItem(profile_id=profile_id, product_id="3", source_title="Alpha", igdb_id=101))
        card(db, 102).hidden = True
        db.commit()
        removed = card(db, 103).id
    assert client.delete(f"/api/v1/cards/{removed}").status_code == 204
    found = offered(client)
    assert set(found) == {"Alpha", "Delta"}
    assert found["Alpha"]["hours_played"] == 3.0
    assert found["Alpha"]["hours_to_beat"] == 10.0
    assert found["Alpha"]["stores"] == ["Steam", "GOG"]
    assert found["Alpha"]["details"] == "Owned · Steam, GOG · About 7 h left"
    assert found["Delta"]["hours_played"] is None
    body = client.get("/api/v1/play-next").json()
    assert body["stores"] == [{"key": "steam", "name": "Steam"}, {"key": "gog", "name": "GOG"}]
    assert body["playing_status"]["name"] == "Playing"
    assert body["skip_status"]["name"] == "Not gonna bother"
    assert set(offered(client, store="gog")) == {"Alpha"}
    assert set(offered(client, max_hours=8)) == {"Alpha"}
    assert client.get("/api/v1/play-next?store=epic").status_code == 422
    assert client.get("/api/v1/play-next?round=51").status_code == 422


def test_stored_bundles_and_missing_playtime_are_read(client, session_factory):
    profile_id = library(session_factory, client, ("Alpha", "Trilogy", "Beta"))
    with session_factory() as db:
        db.get(IGDBGame, 101).raw_data = {"bundles": [102]}
        card(db, 101).finish_date = date(2024, 1, 1)
        db.get(IGDBGame, 103).raw_data = {"total_rating": 90.0, "total_rating_count": 900}
        db.add(
            SteamLibraryItem(profile_id=profile_id, app_id="1", source_title="Beta", igdb_id=103, playtime_forever=0)
        )
        db.add(GOGLibraryItem(profile_id=profile_id, product_id="3", source_title="Beta", igdb_id=103))
        db.commit()
    found = offered(client)
    assert set(found) == {"Beta"}
    assert "not started" not in found["Beta"]["reason"]
    assert found["Beta"]["hours_played"] is None


def test_the_locked_platinum_does_not_block_almost_done(client, session_factory):
    profile_id = library(session_factory, client, ("Alpha",))
    with session_factory() as db:
        db.add(PSNLibraryItem(profile_id=profile_id, title_id="P", source_title="Alpha", igdb_id=101))
        db.commit()
    trophies = [ach(str(i), f"T{i}", earned=True, rarity=50.0) for i in range(8)]
    trophies.append(ach("last", "Last", rarity=30.0, trophy_type="gold"))
    trophies.append(ach("plat", "Platinum", rarity=0.5, trophy_type="platinum"))
    put(session_factory, profile_id, trophies, store="psn", key="P")
    assert options(client)[0]["reason"] == "8 of 10 trophies earned. 2 left."


def test_not_now_hides_a_game_for_30_days_and_undo_brings_it_back(client, session_factory):
    library(session_factory, client, ("Alpha",))
    today = utcnow().date()
    card_id = options(client)[0]["card_id"]
    put_ = client.put(f"/api/v1/play-next/{card_id}/snooze", params={"today": today.isoformat()})
    assert put_.json() == {"card_id": card_id, "snoozed_until": (today + timedelta(days=30)).isoformat()}
    assert options(client) == []
    with session_factory() as db:
        card(db, 101).snoozed_until = today
        db.commit()
    assert [o["name"] for o in options(client)] == ["Alpha"]
    client.put(f"/api/v1/play-next/{card_id}/snooze")
    assert client.delete(f"/api/v1/play-next/{card_id}/snooze").status_code == 204
    assert [o["name"] for o in options(client)] == ["Alpha"]


def test_another_accounts_cards_stay_out_of_reach(client, session_factory):
    library(session_factory, client, ("Alpha",))
    with session_factory() as db:
        stranger, columns = make_profile(db)
        add_card(db, stranger, columns[0], 950, "Theirs", snoozed_until=TODAY)
        db.commit()
        theirs = card(db, 950).id
    assert set(offered(client)) == {"Alpha"}
    assert client.put(f"/api/v1/play-next/{theirs}/snooze").status_code == 404
    assert client.delete(f"/api/v1/play-next/{theirs}/snooze").status_code == 404
    with session_factory() as db:
        assert card(db, 950).snoozed_until == TODAY


def test_change_match_keeps_a_game_set_aside(client, session_factory):
    library(session_factory, client, ("Alpha", "Beta"))
    until = utcnow().date() + timedelta(days=9)
    with session_factory() as db:
        card(db, 101).snoozed_until = until
        db.commit()
    assert client.post("/api/v1/games/101/match", json={"igdb_id": 102}).status_code == 200
    with session_factory() as db:
        assert card(db, 102).snoozed_until == until


def test_scheduled_refresh_reads_early_access_games_again(session_factory, monkeypatch):
    asked = []
    monkeypatch.setattr(upcoming.igdb, "refresh_games", lambda db, ids: asked.extend(ids))
    with session_factory() as db:
        profile, columns = make_profile(db)
        for igdb_id, raw_data in ((1, {"game_status": 4}), (2, {"game_status": 0}), (3, {})):
            db.add(
                IGDBGame(
                    igdb_id=igdb_id,
                    name=str(igdb_id),
                    release_date=date(2020, 1, 1),
                    raw_data=raw_data,
                    fetched_at=utcnow() - timedelta(days=3),
                )
            )
            db.flush()
            add_card(db, profile, columns[0], igdb_id, str(igdb_id))
        db.commit()
        upcoming._refresh_carded(db)
    assert asked == [1]
