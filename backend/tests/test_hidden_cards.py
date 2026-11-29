"""Hidden games: hide and unhide (one and many), exclusion from every list and total, syncs, export and import."""

import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import igdb, import_csv
from app.board import ensure_card
from app.models import BoardCard, BoardColumn, DismissedGame, IGDBGame, SteamLibraryItem
from tests.fakes import wish, wishlist_profile, wishlist_sync
from tests.helpers import ach, new_profile, other_profile, put, seed_board

HIDDEN_NAME = "Zed Hidden"


def card_id(factory, igdb_id):
    with factory() as db:
        return db.scalar(select(BoardCard.id).where(BoardCard.igdb_id == igdb_id))


def board_names(client):
    body = client.get("/api/v1/board").json()
    return {c["name"]: [card["game"]["name"] for card in c["cards"]] for c in body["columns"]}


# ---------------------------------------------------------------------------------------------------
# hide and unhide


def test_hide_and_unhide_one_card_keeps_its_status_and_place(client, session_factory):
    wishlist, _, _ = seed_board(session_factory, client)
    alpha = card_id(session_factory, 101)
    before = client.get("/api/v1/board").json()["columns"][0]["cards"]
    assert [c["game"]["name"] for c in before] == ["Alpha", "Beta"]

    response = client.patch(f"/api/v1/cards/{alpha}", json={"hidden": True})
    assert response.status_code == 200 and response.json()["hidden"] is True
    board = client.get("/api/v1/board").json()
    assert [c["game"]["name"] for c in board["columns"][0]["cards"]] == ["Beta"]
    assert [(c["id"], c["column_id"]) for c in board["hidden"]] == [(alpha, wishlist)]
    assert board["hidden"][0]["game"]["name"] == "Alpha"
    detail = client.get("/api/v1/games/101").json()
    assert detail["card"]["hidden"] is True and detail["card"]["column_id"] == wishlist  # its own page still opens

    assert client.patch(f"/api/v1/cards/{alpha}", json={"hidden": False}).json()["hidden"] is False
    board = client.get("/api/v1/board").json()
    assert board["hidden"] == []
    assert [(c["game"]["name"], c["position"]) for c in board["columns"][0]["cards"]] == [
        ("Alpha", 1024),
        ("Beta", 2048),
    ]


def test_hidden_must_be_a_boolean_and_other_card_fields_leave_it_alone(client, session_factory):
    seed_board(session_factory, client)
    alpha = card_id(session_factory, 101)
    assert client.patch(f"/api/v1/cards/{alpha}", json={"hidden": None}).status_code == 422
    client.patch(f"/api/v1/cards/{alpha}", json={"hidden": True})
    assert client.patch(f"/api/v1/cards/{alpha}", json={"notes": "n"}).json()["hidden"] is True


def test_bulk_hide_and_unhide_are_all_or_nothing(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    a, b, c = (card_id(session_factory, i) for i in (101, 102, 103))
    assert client.post("/api/v1/cards/hidden", json={"card_ids": [a, 9999], "hidden": True}).status_code == 404
    assert client.post("/api/v1/cards/hidden", json={"card_ids": [a, a], "hidden": True}).status_code == 400
    assert client.post("/api/v1/cards/hidden", json={"card_ids": [], "hidden": True}).status_code == 422
    assert client.post("/api/v1/cards/hidden", json={"card_ids": [a]}).status_code == 422
    assert client.get("/api/v1/board").json()["hidden"] == []

    response = client.post("/api/v1/cards/hidden", json={"card_ids": [a, c], "hidden": True})
    assert response.status_code == 200 and response.json() == {"ok": True, "hidden": True, "card_ids": [a, c]}
    body = client.get("/api/v1/board").json()
    assert {x["id"]: x["column_id"] for x in body["hidden"]} == {a: wishlist, c: owned}
    assert board_names(client) == {"Wishlist": ["Beta"], "Owned": [], "Completed": []}

    assert client.post("/api/v1/cards/hidden", json={"card_ids": [a, c], "hidden": False}).status_code == 200
    assert board_names(client) == {"Wishlist": ["Alpha", "Beta"], "Owned": ["Gamma"], "Completed": []}
    assert b  # untouched throughout


def test_another_profiles_card_cannot_be_hidden(client, session_factory):
    seed_board(session_factory, client)
    with session_factory() as db:
        pid = other_profile(session_factory)
        column = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == pid))
        db.add(IGDBGame(igdb_id=900, name="Theirs", slug="t", raw_data={}))
        db.flush()
        card = BoardCard(profile_id=pid, igdb_id=900, column_id=column.id, position=1024)
        db.add(card)
        db.commit()
        theirs = card.id
    assert client.post("/api/v1/cards/hidden", json={"card_ids": [theirs], "hidden": True}).status_code == 404
    assert client.patch(f"/api/v1/cards/{theirs}", json={"hidden": True}).status_code == 404


def test_a_hidden_card_can_still_move_between_statuses_and_a_column_with_one_cannot_be_deleted(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    a = card_id(session_factory, 101)
    client.patch(f"/api/v1/cards/{a}", json={"hidden": True})
    assert client.patch(f"/api/v1/cards/{a}/move", json={"target_column_id": owned}).json()["card"]["hidden"] is True
    assert client.delete(f"/api/v1/columns/{owned}").status_code == 409
    board = client.get("/api/v1/board").json()
    assert board["hidden"][0]["column_id"] == owned


# ---------------------------------------------------------------------------------------------------
# exclusion: one library holding a visible game (1) and a hidden one (2) with the same kinds of data


def seed_two(client, factory):
    """Game 1 "Alpha Visible" and game 2 (HIDDEN_NAME): both unfinished on Owned, each with a Steam item with
    playtime, a fully earned achievement list, an upcoming release, a rating, a target and playtime snapshots
    that went quiet 45 days ago."""
    from tests.helpers import record

    pid, _ = new_profile(client)
    now = datetime.now(timezone.utc)
    with factory() as db:
        owned = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == pid, BoardColumn.name == "Owned"))
        for igdb_id, name in ((1, "Alpha Visible"), (2, HIDDEN_NAME)):
            db.add(
                IGDBGame(
                    igdb_id=igdb_id,
                    name=name,
                    slug=name.lower().replace(" ", "-"),
                    raw_data={"genres": [{"id": 1, "name": "RPG"}]},
                    cover_url=f"//images.igdb.com/{igdb_id}.jpg",
                    ttb_normally=72000,
                    release_date=(now + timedelta(days=20)).date(),
                )
            )
            db.flush()
            db.add(
                BoardCard(
                    profile_id=pid,
                    igdb_id=igdb_id,
                    column_id=owned.id,
                    position=igdb_id * 1024,
                    user_rating=4,
                    target="beat",
                )
            )
            db.add(
                SteamLibraryItem(
                    profile_id=pid,
                    app_id=str(igdb_id * 10),
                    source_title=name,
                    igdb_id=igdb_id,
                    playtime_forever=300,
                    last_played_at=now - timedelta(days=60),
                    raw_data={},
                )
            )
        db.commit()
    for igdb_id in (1, 2):
        key = str(igdb_id * 10)
        put(factory, pid, [ach("a", "Win", earned=True, at=now, rarity=0.5)], key=key)
    for igdb_id in (1, 2):
        record(factory, pid, [(str(igdb_id * 10), igdb_id, 0)], now - timedelta(days=70))
        record(factory, pid, [(str(igdb_id * 10), igdb_id, 300)], now - timedelta(days=60))
        record(factory, pid, [(str(igdb_id * 10), igdb_id, 360)], now - timedelta(days=45))
    return pid


def finish_both(client, factory):
    for igdb_id in (1, 2):
        client.patch(
            f"/api/v1/cards/{card_id(factory, igdb_id)}",
            json={"finish_date": datetime.now(timezone.utc).date().isoformat()},
        )


LISTS = [
    "/api/v1/stats",
    "/api/v1/completion",
    "/api/v1/achievements/recent",
    "/api/v1/upcoming",
    "/api/v1/activity?days=120",
    f"/api/v1/review/{datetime.now(timezone.utc).year}",
]


@pytest.mark.parametrize("path", LISTS)
def test_every_list_drops_a_hidden_game_and_brings_it_back_on_unhide(client, factory, path):
    seed_two(client, factory)
    shown = client.get(path)
    assert shown.status_code == 200
    assert HIDDEN_NAME in shown.text and "Alpha Visible" in shown.text  # the sweep is only meaningful if it shows
    card = card_id(factory, 2)
    client.patch(f"/api/v1/cards/{card}", json={"hidden": True})
    hidden = client.get(path)
    assert HIDDEN_NAME not in hidden.text and "Alpha Visible" in hidden.text
    client.patch(f"/api/v1/cards/{card}", json={"hidden": False})
    assert client.get(path).json() == shown.json()


def test_stats_count_only_visible_games(client, factory):
    seed_two(client, factory)
    finish_both(client, factory)
    both = client.get("/api/v1/stats").json()
    client.patch(f"/api/v1/cards/{card_id(factory, 2)}", json={"hidden": True})
    body = client.get("/api/v1/stats").json()
    assert both["game_count"] == 2 and body["game_count"] == 1
    assert sum(c["count"] for c in body["column_counts"]) == 1
    assert body["playtime"]["total_minutes"] == 300 and body["playtime"]["played_games"] == 1
    assert body["playtime"]["steam_minutes"] == 300 and body["store_counts"]["steam"] == 1
    assert [g["name"] for g in body["top_played"]] == ["Alpha Visible"]
    assert body["finished_count"] == 1 and body["ratings"]["rated"] == 1
    assert body["backlog"]["games"] == 0  # the one visible card is finished
    assert (body["achievements"]["total"], body["achievements"]["unlocked"]) == (1, 1)
    assert body["finished_by_year"][-1]["count"] == 1


def test_progress_numbers_goals_and_badges_ignore_a_hidden_game(client, factory):
    seed_two(client, factory)
    finish_both(client, factory)
    client.put("/api/v1/goals", json={"goal_finished_per_year": 5})
    before = {
        "goals": client.get("/api/v1/goals").json(),
        "badges": client.get("/api/v1/badges").json(),
        "completion": client.get("/api/v1/completion").json(),
    }
    assert before["goals"]["finished"]["done"] == 2
    client.patch(f"/api/v1/cards/{card_id(factory, 2)}", json={"hidden": True})
    goals = client.get("/api/v1/goals").json()
    assert goals["finished"]["done"] == 1
    badges = {b["id"]: b for b in client.get("/api/v1/badges").json()["badges"]}
    earlier = {b["id"]: b for b in before["badges"]["badges"]}
    assert badges["finisher"]["value"] == earlier["finisher"]["value"] - 1
    assert badges["collector"]["value"] == earlier["collector"]["value"] - 1
    assert badges["hunter"]["value"] == earlier["hunter"]["value"] - 1
    completion = client.get("/api/v1/completion").json()
    assert [t["game_name"] for t in completion["trophy_case"]] == ["Alpha Visible"]
    assert completion["pace"]["finished_last_12_months"] == 1
    assert [g["game_name"] for g in completion["targets"]] == ["Alpha Visible"]
    assert sum(m["added"] for m in completion["burndown"]) == 1
    assert sum(m["finished"] for m in completion["burndown"]) == 1


def test_unfinished_lists_ignore_a_hidden_game(client, factory):
    seed_two(client, factory)

    def section():
        return client.get("/api/v1/completion").json()

    assert {g["game_name"] for g in section()["quick_wins"]} == {"Alpha Visible", HIDDEN_NAME}
    assert {g["game_name"] for g in section()["gone_cold"]} == {"Alpha Visible", HIDDEN_NAME}
    before, burn_before = section()["pace"]["backlog"], section()["burndown"][-1]
    client.patch(f"/api/v1/cards/{card_id(factory, 2)}", json={"hidden": True})
    body = section()
    assert [g["game_name"] for g in body["quick_wins"]] == ["Alpha Visible"]
    assert [g["game_name"] for g in body["gone_cold"]] == ["Alpha Visible"]
    assert [g["game_name"] for g in body["targets"]] == ["Alpha Visible"]
    assert before == 2 and body["pace"]["backlog"] == 1
    assert client.get("/api/v1/stats").json()["backlog"]["games"] == 1
    assert (burn_before["added"], body["burndown"][-1]["added"]) == (2, 1)
    assert (burn_before["backlog"], body["burndown"][-1]["backlog"]) == (2, 1)


def test_a_hidden_game_keeps_its_own_page_and_its_achievements(client, factory):
    seed_two(client, factory)
    client.patch(f"/api/v1/cards/{card_id(factory, 2)}", json={"hidden": True})
    assert client.get("/api/v1/games/2").json()["game"]["name"] == HIDDEN_NAME
    assert client.get("/api/v1/games/2/achievements").json()["stores"][0]["summary"]["total"] == 1
    assert client.get("/api/v1/games/2/activity").status_code == 200


def test_the_hidden_tab_data_still_carries_store_and_platinum_info(client, factory):
    seed_two(client, factory)
    client.patch(f"/api/v1/cards/{card_id(factory, 2)}", json={"hidden": True})
    (hidden,) = client.get("/api/v1/board").json()["hidden"]
    assert hidden["stores"][0]["playtime_forever"] == 300
    assert hidden["platinum"] is True  # a fully earned list ("mastered")


# ---------------------------------------------------------------------------------------------------
# syncs


def test_a_steam_sync_neither_unhides_nor_moves_nor_duplicates_a_hidden_card(session_factory, monkeypatch):
    with session_factory() as db:
        uid, cols = wishlist_profile(db)
        owned = [{"appid": 10, "name": "Game 501", "playtime_forever": 30}]
        wishlist_sync(db, uid, monkeypatch, wishlist=[wish(10)], owned=[], igdb_map={"10": 501})
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 501))
        assert card.column_id == cols["Wishlist"].id
        card.hidden = True
        db.commit()
        # Now owned: a visible card would be promoted to Owned; a hidden one stays exactly where it is.
        wishlist_sync(db, uid, monkeypatch, wishlist=[wish(10)], owned=owned, igdb_map={"10": 501})
        cards = db.scalars(select(BoardCard).where(BoardCard.igdb_id == 501)).all()
        assert len(cards) == 1 and cards[0].hidden is True and cards[0].column_id == cols["Wishlist"].id
        assert db.get(SteamLibraryItem, (uid, "10")).playtime_forever == 30  # the store data still updates


def test_ensure_card_returns_the_hidden_card_unchanged(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    with session_factory() as db:
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 101))
        card.hidden = True
        db.commit()
        pid, game = card.profile_id, db.get(IGDBGame, 101)
        found = ensure_card(db, pid, game, default_column="owned", promote_wishlist=True)
        db.commit()
        assert found.id == card.id and found.hidden is True and found.column_id == wishlist
        assert len(db.scalars(select(BoardCard).where(BoardCard.igdb_id == 101)).all()) == 1


# ---------------------------------------------------------------------------------------------------
# export and import


def test_export_includes_hidden_cards_with_the_flag(client, session_factory):
    seed_board(session_factory, client)
    client.patch(f"/api/v1/cards/{card_id(session_factory, 102)}", json={"hidden": True})
    games = {g["title"]: g for g in client.get("/api/v1/export.json").json()["games"]}
    assert games["Beta"]["hidden"] is True and games["Alpha"]["hidden"] is False
    rows = {r["title"]: r for r in csv.DictReader(io.StringIO(client.get("/api/v1/export.csv").text))}
    assert rows["Beta"]["hidden"] == "true" and rows["Alpha"]["hidden"] == ""


def test_the_csv_export_round_trips_the_flag_through_import(client, session_factory, monkeypatch, tmp_path):
    seed_board(session_factory, client)
    client.patch(f"/api/v1/cards/{card_id(session_factory, 102)}", json={"hidden": True})
    path = tmp_path / "export.csv"
    path.write_text(client.get("/api/v1/export.csv").text)
    with session_factory() as db:
        db.execute(BoardCard.__table__.delete())
        db.execute(DismissedGame.__table__.delete())
        db.commit()
    monkeypatch.setattr(
        igdb,
        "get_games_by_ids",
        lambda db, pid, ids: [{"id": i, "name": f"Game {i}", "slug": f"g{i}", "game_type": 0} for i in ids],
    )
    with session_factory() as db:
        profile = import_csv.find_profile(db, db.scalar(select(BoardColumn.profile_id)))
        import_csv.import_rows(db, profile, None, import_csv.read_rows(path))
        hidden = {c.igdb_id: c.hidden for c in db.scalars(select(BoardCard))}
    assert hidden == {101: False, 102: True, 103: False}
