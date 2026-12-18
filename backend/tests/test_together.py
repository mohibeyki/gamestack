from datetime import date

from sqlalchemy import select

from app.models import BoardColumn, IGDBGame, Profile, SteamLibraryItem, User
from tests.helpers import add_card, make_profile, new_profile

STATUSES = ("Wishlist", "Owned", "Completed", "Gave up")


def add_game(db, igdb_id, modes=None):
    raw = {} if modes is None else {"game_modes": modes}
    db.add(IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", slug=f"game-{igdb_id}", raw_data=raw))


def fill(db, profile, columns, library):
    by_name = {c.name: c for c in columns}
    for igdb_id, status, fields in library:
        add_card(db, profile, by_name[status], igdb_id, f"Game {igdb_id}", **fields)


def sam_and_me(client, factory):
    mine_id, _ = new_profile(client)
    with factory() as db:
        for igdb_id, modes in [(1, [1]), (2, [1, 3]), (3, None), (4, [1]), (5, [1]), (6, [1]), (7, [2]), (8, [1])]:
            add_game(db, igdb_id, modes)
        db.flush()
        user = User(display_name="Sam")
        db.add(user)
        db.flush()
        sam, sam_columns = make_profile(db, STATUSES)
        sam.user_id = user.id
        fill(
            db,
            sam,
            sam_columns,
            [
                (1, "Owned", {}),
                (2, "Owned", {}),
                (3, "Wishlist", {}),
                (4, "Wishlist", {}),
                (5, "Completed", {}),
                (6, "Wishlist", {}),
                (7, "Owned", {"hidden": True}),
                (8, "Gave up", {}),
            ],
        )
        db.add(SteamLibraryItem(profile_id=sam.id, app_id="6", source_title="G6", igdb_id=6, playtime_forever=90))
        mine = db.get(Profile, mine_id)
        mine_columns = list(db.scalars(select(BoardColumn).where(BoardColumn.profile_id == mine_id)))
        fill(
            db,
            mine,
            mine_columns,
            [
                (1, "Owned", {}),
                (2, "Owned", {}),
                (3, "Owned", {}),
                (5, "Owned", {"finish_date": date(2026, 1, 1)}),
            ],
        )
        db.commit()
        return mine_id, sam.id


def together(client, ids, **query):
    return client.get("/api/v1/together", params={"people": ",".join(map(str, ids)), **query}).json()


def test_people_lists_caller_first_and_marked(client, session_factory):
    mine_id, sam_id = sam_and_me(client, session_factory)
    people = client.get("/api/v1/people").json()["people"]
    assert [(p["id"], p["me"]) for p in people[:2]] == [(mine_id, True), (sam_id, False)]
    assert people[1]["name"] == "Sam"


def test_ownership_merges_and_ranking_follows_the_rules(client, session_factory):
    mine_id, sam_id = sam_and_me(client, session_factory)
    result = together(client, [mine_id, sam_id])
    games = {g["igdb_id"]: g for g in result["games"]}
    assert [g["igdb_id"] for g in result["games"]] == [2, 1, 3, 6, 4, 5]
    assert games[2]["reason"] == "All 2 own it · Co-op"
    assert games[1]["reason"] == "All 2 own it · Single player"
    assert games[3]["reason"] == "1 of 2 own · Sam wishlisted"
    assert games[3]["multiplayer"] is None
    assert games[4]["reason"] == "Nobody owns it · Sam wishlisted · Single player"
    assert games[5]["reason"].endswith("Finished by everyone")
    assert games[6]["people"] == [{"id": sam_id, "status": "owned", "playtime_minutes": 90, "finished": False}]
    assert games[6]["platforms"] == ["Steam"]
    assert {7, 8}.isdisjoint(games)


def test_multiplayer_filter_keeps_only_known_multiplayer(client, session_factory):
    mine_id, sam_id = sam_and_me(client, session_factory)
    result = together(client, [mine_id, sam_id], multiplayer=1)
    assert [g["igdb_id"] for g in result["games"]] == [2]


def test_one_person_is_a_solo_list_and_unknown_ids_fall_back_to_the_caller(client, session_factory):
    mine_id, _ = sam_and_me(client, session_factory)
    solo = together(client, [mine_id])
    assert [g["igdb_id"] for g in solo["games"]] == [1, 2, 3, 5]
    assert solo["games"][0]["reason"] == "Owned · Single player"
    assert solo["games"][-1]["reason"].endswith("Finished")
    assert together(client, [99999])["people"] == [mine_id]


def test_people_skip_profiles_nobody_owns(client, session_factory):
    mine_id, sam_id = sam_and_me(client, session_factory)
    with session_factory() as db:
        orphan, _ = make_profile(db, STATUSES)
        db.commit()
        orphan_id = orphan.id
    ids = [p["id"] for p in client.get("/api/v1/people").json()["people"]]
    assert ids == [mine_id, sam_id] and orphan_id not in ids
