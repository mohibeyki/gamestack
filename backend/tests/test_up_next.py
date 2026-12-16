"""Up Next queue: order, the limit of five, hidden cards and other profiles' cards."""

from sqlalchemy import select

from app.models import BoardCard, BoardColumn, Profile
from tests.helpers import add_card, make_profile, seed_board


def card_ids(factory, count):
    with factory() as db:
        return list(db.scalars(select(BoardCard.id).order_by(BoardCard.id).limit(count)))


def names(client):
    return [card["game"]["name"] for card in client.get("/api/v1/up-next").json()["cards"]]


def test_queue_keeps_the_order_sent_and_unpins_the_rest(client, session_factory):
    seed_board(session_factory, client)
    alpha, beta, gamma = card_ids(session_factory, 3)
    assert names(client) == []
    put = client.put("/api/v1/up-next", json={"card_ids": [gamma, alpha]})
    assert [c["id"] for c in put.json()["cards"]] == [gamma, alpha]
    assert [c["up_next_position"] for c in put.json()["cards"]] == [1, 2]
    assert client.put("/api/v1/up-next", json={"card_ids": [beta]}).json()["cards"][0]["id"] == beta
    assert len(names(client)) == 1
    assert client.put("/api/v1/up-next", json={"card_ids": []}).json() == {"cards": []}


def test_queue_rejects_more_than_five_repeats_hidden_and_foreign_cards(client, session_factory):
    seed_board(session_factory, client)
    with session_factory() as db:
        owner = db.get(Profile, db.scalar(select(BoardCard.profile_id)))
        column = db.scalar(select(BoardColumn).where(BoardColumn.profile_id == owner.id))
        for i in range(4):
            add_card(db, owner, column, 900 + i, f"Extra {i}")
        stranger, stranger_columns = make_profile(db)
        add_card(db, stranger, stranger_columns[0], 950, "Theirs")
        db.commit()
        theirs = db.scalar(select(BoardCard.id).where(BoardCard.profile_id == stranger.id))
        mine = list(db.scalars(select(BoardCard.id).where(BoardCard.profile_id == owner.id).order_by(BoardCard.id)))
    assert client.put("/api/v1/up-next", json={"card_ids": mine}).status_code == 400
    assert client.put("/api/v1/up-next", json={"card_ids": [mine[0], mine[0]]}).status_code == 400
    assert client.put("/api/v1/up-next", json={"card_ids": [theirs]}).status_code == 404
    client.put("/api/v1/up-next", json={"card_ids": mine[:2]})
    client.patch(f"/api/v1/cards/{mine[0]}", json={"hidden": True})
    assert [c["id"] for c in client.get("/api/v1/up-next").json()["cards"]] == [mine[1]]
    assert client.put("/api/v1/up-next", json={"card_ids": [mine[0]]}).status_code == 404


def test_queue_put_unpins_cards_pinned_by_someone_else_without_loading_them(client, session_factory):
    seed_board(session_factory, client)
    alpha, beta, _ = card_ids(session_factory, 3)
    client.put("/api/v1/up-next", json={"card_ids": [alpha]})
    with session_factory() as db:
        db.get(BoardCard, beta).up_next_position = 1
        db.commit()
    client.put("/api/v1/up-next", json={"card_ids": [alpha]})
    with session_factory() as db:
        pins = {c.id: c.up_next_position for c in db.scalars(select(BoardCard)) if c.up_next_position}
    assert pins == {alpha: 1}
