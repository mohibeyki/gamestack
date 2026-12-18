from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import BoardCard, BoardColumn, IGDBGame, Profile
from tests.helpers import seed_board


def card_ids(session_factory, *igdb_ids):
    with session_factory() as db:
        return [db.scalar(select(BoardCard.id).where(BoardCard.igdb_id == i)) for i in igdb_ids]


def names(client, column_id):
    board = client.get("/api/v1/board").json()
    column = next(c for c in board["columns"] if c["id"] == column_id)
    return [card["game"]["name"] for card in column["cards"]]


def test_moves_cards_to_the_end_in_the_given_order(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 101, 102, 103)
    response = client.post("/api/v1/cards/move", json={"card_ids": [beta, alpha], "target_column_id": owned})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["column_id"] == owned
    assert [c["id"] for c in body["cards"]] == [beta, alpha]
    assert [c["game"]["name"] for c in body["cards"]] == ["Beta", "Alpha"]
    assert body["cards"][0]["position"] < body["cards"][1]["position"]
    assert names(client, owned) == ["Gamma", "Beta", "Alpha"]
    assert names(client, wishlist) == []


def test_undo_recipe_restores_from_the_highest_old_position_down(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 101, 102, 103)

    body = client.post("/api/v1/cards/move", json={"card_ids": [beta, alpha, gamma], "target_column_id": owned}).json()
    previous = {p["card_id"]: p for p in body["previous"]}
    assert previous[alpha]["before_card_id"] == beta
    assert previous[beta]["before_card_id"] is None and previous[gamma]["before_card_id"] is None
    assert [(previous[c]["column_id"], previous[c]["position"]) for c in (alpha, beta, gamma)] == [
        (wishlist, 1024),
        (wishlist, 2048),
        (owned, 1024),
    ]
    for p in sorted(body["previous"], key=lambda p: -p["position"]):
        response = client.patch(
            f"/api/v1/cards/{p['card_id']}/move",
            json={"target_column_id": p["column_id"], "before_card_id": p["before_card_id"]},
        )
        assert response.status_code == 200
    assert names(client, wishlist) == ["Alpha", "Beta"] and names(client, owned) == ["Gamma"]


def test_the_cards_left_behind_are_reindexed_and_a_card_already_there_goes_last(client, session_factory):
    wishlist, owned, completed = seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 101, 102, 103)
    client.post("/api/v1/cards/move", json={"card_ids": [alpha, gamma], "target_column_id": wishlist})
    assert names(client, wishlist) == ["Beta", "Alpha", "Gamma"]

    client.post("/api/v1/cards/move", json={"card_ids": [beta], "target_column_id": wishlist})
    assert names(client, wishlist) == ["Alpha", "Gamma", "Beta"]
    with session_factory() as db:
        positions = [c.position for c in db.scalars(select(BoardCard).order_by(BoardCard.position))]
    assert positions == [1024, 2048, 3072]


def test_a_missing_card_changes_nothing(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 101, 102, 103)
    response = client.post("/api/v1/cards/move", json={"card_ids": [alpha, 99999], "target_column_id": owned})
    assert response.status_code == 404
    assert names(client, wishlist) == ["Alpha", "Beta"] and names(client, owned) == ["Gamma"]


def test_another_profiles_cards_and_columns_are_not_found_and_nothing_moves(client, session_factory):
    wishlist, owned, _ = seed_board(session_factory, client)
    alpha, *_ = card_ids(session_factory, 101)
    with session_factory() as db:
        other = Profile()
        db.add(other)
        db.flush()
        column = BoardColumn(profile_id=other.id, name="Theirs", position=1024)
        db.add(column)
        db.flush()
        db.add(IGDBGame(igdb_id=900, name="Theirs", raw_data={}))
        db.flush()
        foreign = BoardCard(profile_id=other.id, igdb_id=900, column_id=column.id, position=1024)
        db.add(foreign)
        db.commit()
        foreign_id, column_id = foreign.id, column.id
    assert (
        client.post("/api/v1/cards/move", json={"card_ids": [alpha, foreign_id], "target_column_id": owned}).status_code
        == 404
    )
    assert (
        client.post("/api/v1/cards/move", json={"card_ids": [alpha], "target_column_id": column_id}).status_code == 404
    )
    assert names(client, wishlist) == ["Alpha", "Beta"]
    with session_factory() as db:
        assert db.get(BoardCard, foreign_id).column_id == column_id


def test_validation(client, session_factory):
    _, owned, _ = seed_board(session_factory, client)
    alpha, *_ = card_ids(session_factory, 101)
    assert client.post("/api/v1/cards/move", json={"card_ids": [], "target_column_id": owned}).status_code == 422
    assert (
        client.post("/api/v1/cards/move", json={"card_ids": [alpha, alpha], "target_column_id": owned}).status_code
        == 400
    )
    assert (
        client.post("/api/v1/cards/move", json={"card_ids": list(range(501)), "target_column_id": owned}).status_code
        == 422
    )
    assert client.post("/api/v1/cards/move", json={"card_ids": [alpha]}).status_code == 422


def test_moving_into_completed_sets_a_missing_finish_date_and_keeps_an_existing_one(client, session_factory):
    wishlist, owned, completed = seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 101, 102, 103)
    client.patch(f"/api/v1/cards/{beta}", json={"finish_date": "2024-02-03"})

    utc_today = datetime.now(timezone.utc).date()
    day_before, day_after = utc_today - timedelta(days=1), utc_today + timedelta(days=1)
    single = client.patch(f"/api/v1/cards/{alpha}/move", json={"target_column_id": completed, "today": str(day_before)})
    bulk = client.post(
        "/api/v1/cards/move",
        json={"card_ids": [beta, gamma], "target_column_id": completed, "today": str(day_after)},
    )
    assert single.json()["finish_date_set"] == [alpha]
    assert bulk.json()["finish_date_set"] == [gamma]

    def finish_date(card_id):
        with session_factory() as db:
            return str(db.get(BoardCard, card_id).finish_date)

    assert [finish_date(c) for c in (alpha, beta, gamma)] == [str(day_before), "2024-02-03", str(day_after)]
    client.patch(f"/api/v1/cards/{alpha}/move", json={"target_column_id": owned})
    assert finish_date(alpha) == str(day_before)
    client.patch(f"/api/v1/cards/{alpha}/move", json={"target_column_id": wishlist, "today": "2030-01-01"})
    assert finish_date(alpha) == str(day_before)


def test_a_move_without_stamping_leaves_the_finish_date_empty_and_dates_clear_in_bulk(client, session_factory):
    _, owned, completed = seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 101, 102, 103)

    body = client.post("/api/v1/cards/move", json={"card_ids": [alpha, beta], "target_column_id": completed}).json()
    assert body["finish_date_set"] == [alpha, beta]

    unstamped = client.patch(
        f"/api/v1/cards/{gamma}/move", json={"target_column_id": completed, "stamp_finish": False}
    ).json()
    assert unstamped["finish_date_set"] == [] and unstamped["card"]["finish_date"] is None

    cleared = client.post("/api/v1/cards/clear-finish-date", json={"card_ids": [alpha, beta]})
    assert cleared.status_code == 200 and cleared.json()["card_ids"] == [alpha, beta]
    with session_factory() as db:
        assert db.scalars(select(BoardCard.finish_date).where(BoardCard.id.in_([alpha, beta]))).all() == [None, None]
    skipped = client.post("/api/v1/cards/clear-finish-date", json={"card_ids": [alpha, 999999]})
    assert skipped.status_code == 200 and skipped.json()["card_ids"] == [alpha]
