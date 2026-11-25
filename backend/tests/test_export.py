# ruff: noqa: F811  (pytest fixtures shared from test_mvp are re-declared as test arguments)
"""Library export: content, profile isolation, no secrets and the CSV round trip into import_csv."""

import csv
import io
import json
from datetime import date

from sqlalchemy import select

from app import igdb, import_csv
from app.models import (
    BoardCard,
    GameRelationship,
    IGDBGame,
    IntegrationCredential,
    Profile,
    PSNLibraryItem,
    SteamLibraryItem,
)
from app.security import encrypt_secret
from tests.test_mvp import client, session_factory  # noqa: F401  (fixtures)
from tests.test_stats import add_card, make_profile

HEADER = "X-Gamestack-Profile"
SECRETS = ["STEAMID7656119800000000", "sekret-api-key", "npsso-token-value", "acct-12345", "psn-refresh-token"]


def seed(db):
    me, (backlog, done) = make_profile(db, "Zoë / Me!", ("Backlog", "Done"))
    other, (o_backlog, _) = make_profile(db, "Other")
    add_card(db, me, backlog, 1, "Alpha", user_rating=4, notes="=cmd|' /C calc'!A0")
    add_card(db, me, done, 2, "Beta", finish_date=date(2021, 5, 1))
    add_card(db, me, backlog, 3, "Gamma")
    add_card(db, other, o_backlog, 99, "Secret Other Game", notes="private")
    db.add(IGDBGame(igdb_id=50, name="Alpha: DLC", slug="alpha-dlc", raw_data={"game_type": 1}))
    db.flush()
    db.add(GameRelationship(parent_igdb_id=1, child_igdb_id=50, kind="dlc"))
    db.add_all(
        [
            SteamLibraryItem(
                profile_id=me.id,
                app_id="620",
                source_title="Alpha",
                igdb_id=1,
                playtime_forever=90,
                achievements_earned=3,
                achievements_total=10,
                raw_data={"token": SECRETS[0]},
            ),
            PSNLibraryItem(
                profile_id=me.id,
                title_id="PPSA1",
                source_title="Alpha",
                platforms="PS5,PS4",
                igdb_id=1,
                playtime_forever=30,
                trophy_progress=40,
                platinum=True,
                ps_plus=True,
                raw_data={"accountId": SECRETS[3]},
            ),
            SteamLibraryItem(profile_id=other.id, app_id="1", source_title="Other", igdb_id=99, playtime_forever=5),
            IntegrationCredential(
                profile_id=me.id,
                platform="steam",
                encrypted_payload=encrypt_secret(f'{{"steam_id": "{SECRETS[0]}", "api_key": "{SECRETS[1]}"}}'),
            ),
            IntegrationCredential(
                profile_id=me.id,
                platform="psn",
                encrypted_payload=encrypt_secret(f'{{"npsso": "{SECRETS[2]}", "refresh": "{SECRETS[4]}"}}'),
            ),
        ]
    )
    db.commit()
    return me.id, other.id


def test_json_export_content_and_download_headers(client, session_factory):
    with session_factory() as db:
        me_id, _ = seed(db)
    response = client.get("/api/v1/export.json", headers={HEADER: str(me_id)})
    assert response.status_code == 200
    disposition = response.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="gamestack-zo-me-') and disposition.endswith('.json"')
    doc = response.json()
    assert doc["format"] == "gamestack-export" and doc["version"] == 1 and doc["exported_at"]
    assert doc["profile"] == {"name": "Zoë / Me!"}
    assert [s["name"] for s in doc["statuses"]] == ["Backlog", "Done"]
    assert [g["title"] for g in doc["games"]] == ["Alpha", "Gamma", "Beta"]  # status order, then position
    alpha = doc["games"][0]
    assert alpha["igdb_id"] == 1 and alpha["status"] == "Backlog" and alpha["rating"] == 4
    assert alpha["cover_url"] == "//cover/1" and alpha["added"]
    assert alpha["steam"] == [
        {
            "app_id": "620",
            "title": "Alpha",
            "playtime_minutes": 90,
            "last_played_at": None,
            "achievements_earned": 3,
            "achievements_total": 10,
            "achievements": [],
        }
    ]
    assert alpha["playstation"][0] | {"x": 0} == {
        "title_id": "PPSA1",
        "title": "Alpha",
        "platforms": ["PS5", "PS4"],
        "playtime_minutes": 30,
        "last_played_at": None,
        "trophy_progress": 40,
        "platinum": True,
        "ps_plus": True,
        "trophies": [],
        "x": 0,
    }
    assert [d["igdb_id"] for d in alpha["dlc"]] == [50]
    assert doc["games"][2]["finish_date"] == "2021-05-01"


def test_export_is_scoped_to_the_profile_and_needs_one(client, session_factory):
    with session_factory() as db:
        me_id, other_id = seed(db)
    assert client.get("/api/v1/export.json").status_code == 401
    assert client.get("/api/v1/export.csv", headers={HEADER: "9999"}).status_code == 401
    for path in ("export.json", "export.csv"):
        body = client.get(f"/api/v1/{path}", headers={HEADER: str(me_id)}).text
        assert "Secret Other Game" not in body and "private" not in body
    other = client.get("/api/v1/export.json", headers={HEADER: str(other_id)}).json()
    assert [g["title"] for g in other["games"]] == ["Secret Other Game"]
    assert other["games"][0]["steam"][0]["app_id"] == "1" and other["games"][0]["playstation"] == []
    assert "Alpha" not in json.dumps(other)


def test_exports_never_contain_secrets(client, session_factory):
    with session_factory() as db:
        me_id, _ = seed(db)
        stored = [c.encrypted_payload for c in db.scalars(select(IntegrationCredential))]
    for path in ("export.json", "export.csv"):
        body = client.get(f"/api/v1/{path}", headers={HEADER: str(me_id)}).text
        for secret in SECRETS + stored:
            assert secret not in body
        for word in ("encrypted", "npsso", "api_key", "token", "password", "account"):
            assert word not in body.lower()


def test_csv_export_rows_and_formula_neutralising(client, session_factory):
    with session_factory() as db:
        me_id, _ = seed(db)
    response = client.get("/api/v1/export.csv", headers={HEADER: str(me_id)})
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"].endswith('.csv"')
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert [r["igdb_id"] for r in rows] == ["1", "3", "2"]
    alpha = rows[0]
    assert alpha["status"] == "Backlog" and alpha["rating"] == "4"
    assert alpha["steam_app_id"] == "620" and alpha["steam_playtime_minutes"] == "90"
    assert alpha["steam_achievements_earned"] == "3" and alpha["steam_achievements_total"] == "10"
    assert alpha["psn_platforms"] == "PS5|PS4" and alpha["psn_platinum"] == "true" and alpha["psn_plus"] == "true"
    assert alpha["notes"].startswith("'=")
    assert rows[1]["steam_app_id"] == "" and rows[2]["finish_date"] == "2021-05-01"


def test_csv_round_trips_into_import_csv(client, session_factory, monkeypatch, tmp_path):
    with session_factory() as db:
        me_id, _ = seed(db)
        empty, _ = make_profile(db, "Empty", ("Backlog", "Done"))
        db.commit()
        empty_id = empty.id
    path = tmp_path / "export.csv"
    path.write_text(client.get("/api/v1/export.csv", headers={HEADER: str(me_id)}).text, encoding="utf-8")
    monkeypatch.setattr(
        igdb,
        "get_games_by_ids",
        lambda db, profile_id, ids: [{"id": i, "name": f"Game {i}", "slug": f"g{i}", "game_type": 0} for i in ids],
    )
    with session_factory() as db:
        profile = db.get(Profile, empty_id)
        summary = import_csv.import_rows(db, profile, None, import_csv.read_rows(path))
        assert summary.failed == [] and len(summary.added) == 3
        cards = db.scalars(select(BoardCard).where(BoardCard.profile_id == empty_id)).all()
        placed = {c.igdb_id: c.column.name for c in cards}
        by_position = sorted(cards, key=lambda c: c.position)
        assert [c.igdb_id for c in by_position if c.column.name == "Backlog"] == [1, 3]
    assert placed == {1: "Backlog", 2: "Done", 3: "Backlog"}


def test_csv_status_is_formula_guarded_and_round_trips(client, session_factory, monkeypatch, tmp_path):
    with session_factory() as db:
        me, (evil, plain) = make_profile(db, "Evil", ("=HYPERLINK(1)", "-Later"))
        add_card(db, me, evil, 1, "Alpha")
        add_card(db, me, plain, 2, "Beta")
        target, _ = make_profile(db, "Target", ("=HYPERLINK(1)", "-Later"))
        db.commit()
        me_id, target_id = me.id, target.id
    text = client.get("/api/v1/export.csv", headers={HEADER: str(me_id)}).text
    rows = list(csv.DictReader(io.StringIO(text)))
    assert [r["status"] for r in rows] == ["'=HYPERLINK(1)", "'-Later"]
    path = tmp_path / "export.csv"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(
        igdb,
        "get_games_by_ids",
        lambda db, profile_id, ids: [{"id": i, "name": f"Game {i}", "slug": f"g{i}", "game_type": 0} for i in ids],
    )
    with session_factory() as db:
        summary = import_csv.import_rows(db, db.get(Profile, target_id), None, import_csv.read_rows(path))
        assert summary.failed == [] and len(summary.added) == 2
        placed = {
            c.igdb_id: c.column.name for c in db.scalars(select(BoardCard).where(BoardCard.profile_id == target_id))
        }
    assert placed == {1: "=HYPERLINK(1)", 2: "-Later"}
