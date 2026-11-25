from sqlalchemy import select

from app import main
from app.board import ensure_card
from app.database import Base
from app.integrations import credentials_for
from app.models import (
    Achievement,
    BoardCard,
    BoardColumn,
    DismissedGame,
    GOGLibraryItem,
    IGDBGame,
    IntegrationCredential,
    PlaytimeSnapshot,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
    SteamWishlistItem,
    SyncRun,
)
from app.profiles import current_profile
from tests.helpers import HEADER, new_profile


def add_game(factory, igdb_id=1):
    with factory() as db:
        db.add(IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", raw_data={}))
        db.commit()


def test_fresh_install_has_no_profiles_and_the_picker_creates_them(client, factory):
    assert client.get("/api/v1/profiles").json() == {"profiles": []}
    assert client.get("/api/v1/board").status_code == 401  # nothing is chosen yet
    pid, headers = new_profile(client, "Sam")
    assert len(client.get("/api/v1/board", headers=headers).json()["columns"]) == 7
    assert client.get("/api/v1/profiles").json()["profiles"] == [{"id": pid, "name": "Sam"}]


def test_a_profile_must_be_chosen_and_must_exist(client):
    assert client.get("/api/v1/board").status_code == 401
    assert client.get("/api/v1/board", headers={HEADER: "abc"}).status_code == 401
    assert client.get("/api/v1/board", headers={HEADER: "999"}).status_code == 401
    # Probes and the picker work without a choice.
    assert client.get("/api/v1/health").status_code == 200
    assert client.get("/api/v1/ready").status_code == 200
    assert client.get("/api/v1/profiles").status_code == 200


def test_every_route_except_the_open_ones_needs_the_chosen_profile():
    from fastapi.routing import APIRoute

    def depends_on_profile(dependant):
        return dependant.call is current_profile or any(depends_on_profile(d) for d in dependant.dependencies)

    open_routes = {"/api/v1/health", "/api/v1/ready"}
    unguarded = [
        f"{sorted(route.methods)} {route.path}"
        for route in main.app.routes
        if isinstance(route, APIRoute)
        and route.path.startswith("/api/v1")
        and route.path not in open_routes
        and not (route.path == "/api/v1/profiles" or route.path.startswith("/api/v1/profiles/"))
        and not depends_on_profile(route.dependant)
    ]
    assert unguarded == []


def test_profile_names_are_cleaned_and_unique_ignoring_case(client):
    new_profile(client, "  Sam   Smith ")
    assert client.get("/api/v1/profiles").json()["profiles"][0]["name"] == "Sam Smith"
    assert client.post("/api/v1/profiles", json={"name": "sam smith"}).status_code == 409
    assert client.post("/api/v1/profiles", json={"name": "   "}).status_code == 400
    assert client.post("/api/v1/profiles", json={"name": "x" * 41}).status_code == 422
    other_id, _ = new_profile(client, "Alex")
    assert client.patch(f"/api/v1/profiles/{other_id}", json={"name": "SAM SMITH"}).status_code == 409
    renamed = client.patch(f"/api/v1/profiles/{other_id}", json={"name": "Alexandra"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Alexandra"
    assert client.patch("/api/v1/profiles/999", json={"name": "Nobody"}).status_code == 404


def test_profiles_are_isolated_from_each_other(client, factory):
    add_game(factory)
    _, alice = new_profile(client, "Alice")
    _, bob = new_profile(client, "Bob")
    assert client.post("/api/v1/columns", json={"name": "Alice only"}, headers=alice).status_code == 201
    names = [c["name"] for c in client.get("/api/v1/board", headers=bob).json()["columns"]]
    assert "Alice only" not in names and len(names) == 7

    a_cols = client.get("/api/v1/board", headers=alice).json()["columns"]
    b_cols = client.get("/api/v1/board", headers=bob).json()["columns"]
    with factory() as db:
        card = ensure_card(db, int(alice[HEADER]), db.get(IGDBGame, 1), a_cols[0]["id"])
        db.commit()
        card_id = card.id
    # Bob cannot read, edit, move or delete Alice's rows: for him they do not exist.
    assert client.patch(f"/api/v1/cards/{card_id}", json={"notes": "x"}, headers=bob).status_code == 404
    move = {"target_column_id": b_cols[0]["id"]}
    assert client.patch(f"/api/v1/cards/{card_id}/move", json=move, headers=bob).status_code == 404
    assert client.patch(f"/api/v1/columns/{a_cols[0]['id']}", json={"name": "x"}, headers=bob).status_code == 404
    assert client.delete(f"/api/v1/columns/{a_cols[0]['id']}", headers=bob).status_code == 404
    # Alice cannot move her card into Bob's column or add a game to it.
    assert client.patch(f"/api/v1/cards/{card_id}/move", json=move, headers=alice).status_code == 404
    resp = client.post("/api/v1/games", json={"igdb_id": 1, "column_id": b_cols[0]["id"]}, headers=alice)
    assert resp.status_code == 400
    ids = [c["id"] for c in a_cols]
    assert client.put("/api/v1/columns/order", json={"column_ids": ids}, headers=bob).status_code == 400
    assert client.get("/api/v1/games/1", headers=alice).json()["card"]["id"] == card_id
    assert client.get("/api/v1/games/1", headers=bob).json()["card"] is None


def test_same_game_can_be_on_two_boards(client, factory):
    add_game(factory)
    a, _ = new_profile(client, "Alice")
    b, _ = new_profile(client, "Bob")
    with factory() as db:
        for pid in (a, b):
            assert ensure_card(db, pid, db.get(IGDBGame, 1)) is not None
        db.commit()
        assert len(db.scalars(select(BoardCard)).all()) == 2


def _seed_every_profile_table(factory, pid):
    """One minimal row in every table that has a profile_id column. Returns the models seeded."""
    with factory() as db:
        column = db.scalars(select(BoardColumn).where(BoardColumn.profile_id == pid)).first()  # a default one
        rows = [
            column,
            BoardCard(profile_id=pid, igdb_id=1, column_id=column.id, position=1024),
            DismissedGame(profile_id=pid, igdb_id=2),
            SteamLibraryItem(profile_id=pid, app_id="10", source_title="X", raw_data={}),
            SteamWishlistItem(profile_id=pid, app_id="20"),
            PSNLibraryItem(profile_id=pid, title_id="concept:1", source_title="X", raw_data={}),
            GOGLibraryItem(profile_id=pid, product_id="30", source_title="X", raw_data={}),
            Achievement(
                profile_id=pid, store="steam", item_key="10", game_key="10", achievement_id="a", name="Achievement"
            ),
            PlaytimeSnapshot(profile_id=pid, store="steam", item_key="10", playtime_minutes=60),
            SyncRun(profile_id=pid, platform="steam", status="completed", summary={}),
            IntegrationCredential(profile_id=pid, platform="steam", encrypted_payload="secret"),
        ]
        db.add_all(rows[1:])  # the column already exists
        db.commit()
        return {type(row) for row in rows}


def test_deleting_a_profile_removes_every_row_it_owns_and_nothing_of_the_others(client, factory):
    add_game(factory, 1)
    add_game(factory, 2)
    a, alice = new_profile(client, "Alice")
    b, bob = new_profile(client, "Bob")
    for pid in (a, b):
        seeded = _seed_every_profile_table(factory, pid)
    scoped = {
        mapper.class_
        for mapper in Base.registry.mappers
        if "profile_id" in mapper.columns and mapper.class_ is not Profile
    }
    assert seeded == scoped, "seed every table with a profile_id column here, and delete it in delete_profile"

    assert client.delete(f"/api/v1/profiles/{a}").status_code == 204
    with factory() as db:
        assert db.get(Profile, a) is None
        for model in scoped:
            rows = db.scalars(select(model)).all()
            assert rows and {row.profile_id for row in rows} == {b}, model
    assert client.get("/api/v1/board", headers=alice).status_code == 401  # the stale choice is rejected
    assert client.get("/api/v1/board", headers=bob).status_code == 200
    assert client.delete(f"/api/v1/profiles/{a}").status_code == 404


def test_profile_limit(client, monkeypatch):
    from app import profiles

    monkeypatch.setattr(profiles, "MAX_PROFILES", 2)
    new_profile(client, "One")
    new_profile(client, "Two")
    assert client.post("/api/v1/profiles", json={"name": "Three"}).status_code == 409


def test_clearing_notes_with_null_does_not_500(client, factory):
    add_game(factory)
    pid, headers = new_profile(client, "Sam")
    column = client.get("/api/v1/board", headers=headers).json()["columns"][0]["id"]
    with factory() as db:
        card_id = ensure_card(db, pid, db.get(IGDBGame, 1), column).id
        db.commit()
    assert client.patch(f"/api/v1/cards/{card_id}", json={"notes": "hi"}, headers=headers).status_code == 200
    cleared = client.patch(f"/api/v1/cards/{card_id}", json={"notes": None}, headers=headers)
    assert cleared.status_code == 200 and cleared.json()["notes"] == ""


def test_security_headers_present(client):
    response = client.get("/api/v1/health")
    assert response.headers["x-content-type-options"] == "nosniff"
    csp = response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp
    # Store artwork and achievement icons are allowed to load.
    for source in ("https://image.api.playstation.com", "https://*.playstation.net", "https://*.steamstatic.com"):
        assert source in csp


def test_steam_id_is_personal_but_the_api_key_can_be_shared(client, factory, settings_env):
    settings_env(steam_api_key="shared-key")
    _, alice = new_profile(client, "Alice")
    _, bob = new_profile(client, "Bob")
    assert client.get("/api/v1/integrations", headers=alice).json()["steam"] == {
        "configured": False,
        "steam_id_hint": None,
        "shared_key": True,
        "import_wishlist": True,
    }
    saved = client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=alice)
    assert saved.status_code == 200
    assert client.get("/api/v1/integrations", headers=alice).json()["steam"]["configured"] is True
    assert client.get("/api/v1/integrations", headers=bob).json()["steam"]["configured"] is False
    with factory() as db:
        assert credentials_for(db, int(bob[HEADER]), "steam") == {
            "api_key": "shared-key",
            "steam_id": "",
            "import_wishlist": True,
        }


def test_a_second_sync_is_refused_while_one_is_active_and_runs_are_per_profile(
    client, factory, settings_env, monkeypatch
):
    settings_env(steam_api_key="shared-key")
    monkeypatch.setattr(main, "_run_sync_task", lambda run_id: None)
    pid, alice = new_profile(client, "Alice")
    _, bob = new_profile(client, "Bob")
    client.put("/api/v1/integrations/steam", json={"steam_id": "76561198000000000"}, headers=alice)
    first = client.post("/api/v1/sync/steam", headers=alice)
    assert first.status_code == 202
    assert client.post("/api/v1/sync/steam", headers=alice).status_code == 409
    assert client.get(f"/api/v1/sync/runs/{first.json()['id']}", headers=bob).status_code == 404
    assert client.get("/api/v1/sync/runs", headers=bob).json()["runs"] == []


def test_completed_falls_back_to_owned_not_the_wishlist(factory):
    with factory() as db:
        profile = Profile(name="Renamer", name_key="renamer")
        db.add(profile)
        db.flush()
        db.add_all(
            [
                BoardColumn(profile_id=profile.id, name="Wishlist", position=1024),
                BoardColumn(profile_id=profile.id, name="Owned", position=2048),
                BoardColumn(profile_id=profile.id, name="Done", position=3072),
                IGDBGame(igdb_id=1, name="A", raw_data={}),
                IGDBGame(igdb_id=2, name="B", raw_data={}),
            ]
        )
        db.flush()
        assert ensure_card(db, profile.id, db.get(IGDBGame, 1), default_column="completed").column.name == "Owned"
        owned = db.scalar(select(BoardColumn).where(BoardColumn.name == "Owned"))
        db.delete(owned)
        db.flush()
        assert ensure_card(db, profile.id, db.get(IGDBGame, 2), default_column="completed").column.name == "Wishlist"


def test_ensure_card_survives_losing_a_race_with_another_insert(factory):
    with factory() as db:
        profile = Profile(name="Racer", name_key="racer")
        db.add(profile)
        db.flush()
        column = BoardColumn(profile_id=profile.id, name="Owned", position=1024)
        game = IGDBGame(igdb_id=1, name="A", raw_data={})
        db.add_all([column, game])
        db.flush()
        winner = BoardCard(profile_id=profile.id, igdb_id=1, column_id=column.id, position=1024, notes="mine")
        db.add(winner)
        db.commit()
        # The lookup misses the card, as it does when a concurrent sync inserts it right after the SELECT.
        real_scalar, misses = db.scalar, []

        def scalar(statement, *args, **kwargs):
            if not misses:
                misses.append(1)
                return None
            return real_scalar(statement, *args, **kwargs)

        db.scalar = scalar
        card = ensure_card(db, profile.id, game, default_column="owned")
        assert card.id == winner.id and card.notes == "mine"
        db.add(BoardColumn(profile_id=profile.id, name="Later", position=2048))
        db.commit()  # the session is still usable: the failed insert did not poison the transaction
        assert len(db.scalars(select(BoardCard)).all()) == 1
