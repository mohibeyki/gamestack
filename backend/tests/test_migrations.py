"""Migrations: the upgraded schema equals the models, every downgrade runs, and the data migrations keep data."""

import json
import sqlite3

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BoardCard, BoardColumn, IGDBGame, Profile
from tests.helpers import alembic


def schema(engine):
    """Everything about every table that a migration could get wrong: columns, keys, indexes and cascades."""
    insp = inspect(engine)
    tables = {}
    for name in sorted(set(insp.get_table_names()) - {"alembic_version"}):
        tables[name] = {
            "columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in insp.get_columns(name)},
            "primary_key": insp.get_pk_constraint(name)["constrained_columns"],
            "unique": sorted(tuple(u["column_names"]) for u in insp.get_unique_constraints(name)),
            "indexes": sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in insp.get_indexes(name)),
            "foreign_keys": sorted(
                (
                    tuple(fk["constrained_columns"]),
                    fk["referred_table"],
                    tuple(fk["referred_columns"]),
                    (fk.get("options") or {}).get("ondelete"),
                )
                for fk in insp.get_foreign_keys(name)
            ),
        }
    return tables


def model_schema():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return schema(engine)


def test_upgrading_to_head_builds_exactly_the_schema_of_the_models(tmp_path):
    db_file = tmp_path / "up.db"
    alembic(db_file, "upgrade", "head")
    migrated, expected = schema(create_engine(f"sqlite:///{db_file}")), model_schema()
    assert migrated.keys() == expected.keys()
    for table in expected:
        assert migrated[table] == expected[table], table


def test_downgrading_to_the_profiles_migration_and_upgrading_again_restores_the_schema(tmp_path):
    db_file = tmp_path / "round-trip.db"
    alembic(db_file, "upgrade", "head")
    engine = create_engine(f"sqlite:///{db_file}")
    with Session(engine) as db:
        me = Profile()
        db.add(me)
        db.flush()
        column = BoardColumn(profile_id=me.id, name="Owned", position=1024)
        db.add_all([column, IGDBGame(igdb_id=5, name="Old", raw_data={})])
        db.flush()
        db.add(BoardCard(profile_id=me.id, igdb_id=5, column_id=column.id, position=1024, notes="keep me"))
        db.commit()
    engine.dispose()

    # Downgrading below the profiles migration is refused on purpose (it would merge every profile's data).
    alembic(db_file, "downgrade", "0004_profiles")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT igdb_id, notes FROM board_cards").fetchall() == [(5, "keep me")]
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (1,)

    alembic(db_file, "upgrade", "head")
    assert schema(create_engine(f"sqlite:///{db_file}")) == model_schema()


def test_the_single_user_migrations_downgrade_to_nothing(tmp_path):
    db_file = tmp_path / "old.db"
    alembic(db_file, "upgrade", "0003_user_rating_1_to_5")
    alembic(db_file, "downgrade", "base")
    assert set(inspect(create_engine(f"sqlite:///{db_file}")).get_table_names()) <= {"alembic_version"}


def _legacy_db(tmp_path, with_data):
    """A single-user (pre-profiles) database, upgraded to head."""
    db_file = tmp_path / "legacy.db"
    alembic(db_file, "upgrade", "0003_user_rating_1_to_5")
    if with_data:
        with sqlite3.connect(db_file) as con:
            con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (5,'Old','{}','2026-01-01')")
            con.execute("INSERT INTO board_columns (id,name,position,created_at) VALUES (9,'Owned',1024,'2026-01-01')")
            con.execute(
                "INSERT INTO board_cards (igdb_id,column_id,position,notes,user_rating,created_at,updated_at)"
                " VALUES (5,9,1024,'keep me',4,'2026-01-01','2026-01-01')"
            )
            con.execute(
                "INSERT INTO steam_library_items (app_id,source_title,app_type,igdb_id,raw_data,first_seen_at,"
                "last_seen_at,updated_at) VALUES ('10','Old','game',5,'{}','2026-01-01','2026-01-01','2026-01-01')"
            )
            con.execute(
                "INSERT INTO integration_credentials (platform,encrypted_payload,updated_at)"
                " VALUES ('steam','x','2026-01-01')"
            )
    alembic(db_file, "upgrade", "head")
    return db_file


def test_upgrade_gives_existing_data_to_one_profile(tmp_path):
    db_file = _legacy_db(tmp_path, with_data=True)
    with sqlite3.connect(db_file) as con:
        (me,) = con.execute("SELECT id FROM profiles").fetchone()
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (1,)
        assert con.execute("SELECT profile_id, notes, user_rating FROM board_cards").fetchall() == [(me, "keep me", 4)]
        assert con.execute("SELECT profile_id FROM board_columns WHERE id=9").fetchone() == (me,)
        assert con.execute("SELECT profile_id, app_id FROM steam_library_items").fetchall() == [(me, "10")]
        assert con.execute("SELECT profile_id, platform FROM integration_credentials").fetchall() == [(me, "steam")]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        fks = {row[2] for row in con.execute("PRAGMA foreign_key_list(board_cards)")}
        assert fks == {"profiles", "igdb_games", "board_columns"}  # still points at the renamed table


def test_upgrade_of_an_empty_database_creates_no_profile(tmp_path):
    db_file = _legacy_db(tmp_path, with_data=False)
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (0,)


def test_migration_0006_marks_existing_items_as_played(tmp_path):
    db_file = tmp_path / "up.db"
    alembic(db_file, "upgrade", "0005_psn_library")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO psn_library_items (profile_id,title_id,source_title,platforms,app_type,raw_data,"
            "first_seen_at,last_seen_at,updated_at) VALUES (1,'concept:1','X','PS5','game','{}',"
            "'2026-01-01','2026-01-01','2026-01-01')"
        )
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT sources, ps_plus, platinum FROM psn_library_items").fetchone() == ("played", 0, 0)


def test_upgraded_installs_are_queued_for_an_achievements_backfill(tmp_path):
    db_file = tmp_path / "up.db"
    alembic(db_file, "upgrade", "0010_achievements")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO steam_library_items (profile_id,app_id,source_title,playtime_forever,achievements_playtime,"
            "app_type,first_seen_at,last_seen_at,updated_at,achievements_earned,achievements_total,raw_data) VALUES (1,'10','Hades',60,60,'game','2026-01-01','2026-01-01','2026-01-01',2,4,'{}')"
        )
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT achievements_playtime, achievements_earned FROM steam_library_items").fetchone() == (
            None,
            2,
        )


def test_a_database_behind_head_is_copied_to_bak_before_upgrading_and_a_current_one_is_not(tmp_path):
    from alembic.config import Config

    from app.migrate import BACKEND, backup_before_upgrade

    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    db_file = tmp_path / "old.db"
    alembic(db_file, "upgrade", "0017")
    engine = create_engine(f"sqlite:///{db_file}")

    backup = backup_before_upgrade(cfg, engine)

    assert backup == tmp_path / "old.db.bak-0017_drop_steam_schema_failures"
    assert sqlite3.connect(backup).execute("select version_num from alembic_version").fetchone() == (
        "0017_drop_steam_schema_failures",
    )
    backup.write_bytes(b"good copy")
    assert backup_before_upgrade(cfg, engine) == backup  # a rerun keeps the existing copy
    assert backup.read_bytes() == b"good copy"
    backup.unlink()
    assert backup_before_upgrade(cfg, engine) == backup

    alembic(db_file, "upgrade", "head")
    backup.unlink()
    assert backup_before_upgrade(cfg, engine) is None
    assert not backup.exists()
    assert backup_before_upgrade(cfg, create_engine("sqlite://")) is None


def test_the_accounts_migration_keeps_the_head_id_of_the_unreleased_chain():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.migrate import BACKEND

    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    accounts = script.get_revision("0022_admins_from_env")  # a database already at the old head needs no re-run
    assert accounts.down_revision == "0019_card_target"
    ids = [rev.revision for rev in script.walk_revisions()]
    assert not [i for i in ids if i.startswith(("0020", "0021"))]
    assert script.get_current_head() == "0032_service_credentials"


def test_accounts_migration_from_0019_keeps_profiles_and_their_data(tmp_path):
    db_file = tmp_path / "accounts.db"
    alembic(db_file, "upgrade", "0019_card_target")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Me', 'me', '2026-01-01')")
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Sam', 'sam', '2026-01-01')")
        con.execute(
            "INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (1, 'Owned', 1, '2026-01-01')"
        )
    alembic(db_file, "upgrade", "0022_admins_from_env")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT name, user_id FROM profiles ORDER BY id").fetchall() == [("Me", None), ("Sam", None)]
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('a', '2026-01-01')")
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('b', '2026-01-01')")
        # Here a name still belongs to one user at a time, as before 0023.
        con.execute("INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'X', 'x', '2026-01-01')")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'x', 'x', '2026-01-01')")
        con.rollback()
        con.execute("DELETE FROM profiles WHERE user_id = 1")
        con.commit()
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT id, user_id FROM profiles ORDER BY id").fetchall() == [(1, None), (2, None)]
        assert con.execute("SELECT profile_id FROM board_columns WHERE name != 'Playing'").fetchall() == [(1,)]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert {row[2] for row in con.execute("PRAGMA foreign_key_list(board_columns)")} == {"profiles"}
        assert {row[1] for row in con.execute("PRAGMA table_info(profiles)")} == {
            "id",
            "user_id",
            "created_at",
            "goal_finished_per_year",
            "goal_platinums_per_year",
        }
    assert schema(create_engine(f"sqlite:///{db_file}")) == model_schema()


def test_a_database_at_the_old_head_keeps_its_users_and_loses_only_the_names(tmp_path):
    db_file = tmp_path / "old-head.db"
    alembic(db_file, "upgrade", "0022_admins_from_env")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('alice', '2026-01-01')")
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('bob', '2026-01-01')")
        con.execute("INSERT INTO discord_accounts VALUES (1, 1, '111', 'alice', NULL, '2026-01-01')")
        con.execute(
            "INSERT INTO sessions (user_id, token_hash, created_at, expires_at, last_seen_at) "
            "VALUES (1, 'h', '2026-01-02', '2099-01-01', '2026-01-02')"
        )
        con.execute("INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'Alice', 'alice', '2026')")
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Old', 'old', '2026')")  # unowned
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Older', 'older', '2026')")
        con.execute("INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (1, 'A', 1, '2026')")
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT id, user_id FROM profiles ORDER BY id").fetchall() == [(1, 1), (2, None), (3, None)]
        assert con.execute("SELECT display_name FROM users ORDER BY id").fetchall() == [("alice",), ("bob",)]
        assert con.execute("SELECT user_id, token_hash FROM sessions").fetchall() == [(1, "h")]
        assert con.execute("SELECT profile_id FROM board_columns WHERE name != 'Playing'").fetchall() == [(1,)]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        with pytest.raises(sqlite3.IntegrityError):  # one profile per user from now on
            con.execute("INSERT INTO profiles (user_id, created_at) VALUES (1, '2026')")


def test_one_profile_per_account_refuses_to_upgrade_when_a_user_has_several(tmp_path):
    db_file = tmp_path / "many.db"
    alembic(db_file, "upgrade", "0022_admins_from_env")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('alice', '2026-01-01')")
        for name in ("One", "Two", "Three"):
            con.execute(
                "INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, ?, ?, '2026')",
                (name, name.lower()),
            )
    with pytest.raises(RuntimeError, match=r"user 1 owns profiles 1, 2, 3"):
        alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone() == ("0022_admins_from_env",)
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (3,)  # nothing was deleted or changed
        con.execute("UPDATE profiles SET user_id = NULL WHERE id > 1")
    alembic(db_file, "upgrade", "head")  # after the owner reassigns two of them it goes through
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT id, user_id FROM profiles ORDER BY id").fetchall() == [(1, 1), (2, None), (3, None)]


def _boards_at_0024(tmp_path, boards):
    """A database at 0024 with one profile per entry of `boards` (a list of (name, position) lists); returns its file."""
    db_file = tmp_path / "playing.db"
    alembic(db_file, "upgrade", "0024_sync_progress")
    with sqlite3.connect(db_file) as con:
        for index, columns in enumerate(boards, 1):
            con.execute("INSERT INTO profiles (id, created_at) VALUES (?, '2026-01-01')", (index,))
            for name, position in columns:
                con.execute(
                    "INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (?,?,?,'2026-01-01')",
                    (index, name, position),
                )
    return db_file


def _names(db_file, profile_id):
    with sqlite3.connect(db_file) as con:
        return con.execute(
            "SELECT name, position FROM board_columns WHERE profile_id=? ORDER BY position", (profile_id,)
        ).fetchall()


OLD_BOARD = [("Wishlist", 1024), ("Owned", 2048), ("Playlist", 3072), ("Finished", 4096)]


def test_playing_status_is_added_once_after_owned_and_later_positions_shift(tmp_path):
    db_file = _boards_at_0024(tmp_path, [OLD_BOARD])
    alembic(db_file, "upgrade", "head")
    assert _names(db_file, 1) == [
        ("Wishlist", 1024), ("Owned", 2048), ("Playing", 3072), ("Playlist", 4096), ("Finished", 5120),
    ]  # fmt: skip


def test_playing_status_leaves_boards_that_already_have_one_alone_in_any_case(tmp_path):
    custom = [("Owned", 1024), (" playing ", 2048), ("Finished", 3072)]
    db_file = _boards_at_0024(tmp_path, [custom, OLD_BOARD])
    alembic(db_file, "upgrade", "head")
    assert _names(db_file, 1) == custom
    assert [n for n, _ in _names(db_file, 2)].count("Playing") == 1


def test_playing_status_goes_last_on_a_board_without_owned_and_is_idempotent(tmp_path):
    db_file = _boards_at_0024(tmp_path, [[("Backlog", 1024), ("Done", 2048)]])
    alembic(db_file, "upgrade", "head")
    assert _names(db_file, 1) == [("Backlog", 1024), ("Done", 2048), ("Playing", 3072)]
    alembic(db_file, "downgrade", "0024_sync_progress")
    alembic(db_file, "upgrade", "head")
    assert [n for n, _ in _names(db_file, 1)].count("Playing") == 1


def test_playing_status_downgrade_removes_it_only_when_empty(tmp_path):
    db_file = _boards_at_0024(tmp_path, [OLD_BOARD, OLD_BOARD])
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        playing = con.execute("SELECT id FROM board_columns WHERE profile_id=2 AND name='Playing'").fetchone()[0]
        con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (5,'G','{}','2026-01-01')")
        con.execute(
            "INSERT INTO board_cards (profile_id,igdb_id,column_id,position,notes,created_at,updated_at)"
            " VALUES (2,5,?,1024,'','2026-01-01','2026-01-01')",
            (playing,),
        )
    alembic(db_file, "downgrade", "0024_sync_progress")
    assert [n for n, _ in _names(db_file, 1)] == ["Wishlist", "Owned", "Playlist", "Finished"]
    assert "Playing" in [n for n, _ in _names(db_file, 2)]  # holds a game: kept, never deleted


def test_new_libraries_start_with_a_playing_status_after_owned(client):
    board = client.get("/api/v1/board").json()
    names = [c["name"] for c in sorted(board["columns"], key=lambda c: c["position"])]
    assert names == ["Wishlist", "Owned", "Playing", "Playlist", "Finished", "Completed", "Gave up", "Not gonna bother"]


def test_trophy_groups_migration_creates_the_table_and_downgrades(tmp_path):
    db_file = tmp_path / "groups.db"
    alembic(db_file, "upgrade", "0026_psn_accounts")
    alembic(db_file, "upgrade", "0027_trophy_groups")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO trophy_groups VALUES ('NPWR1_00', '001', 'Extra Pack', NULL)")
        assert con.execute("SELECT name FROM trophy_groups").fetchall() == [("Extra Pack",)]
    alembic(db_file, "downgrade", "0026_psn_accounts")
    with sqlite3.connect(db_file) as con:
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'trophy_groups'").fetchall()


def test_hidden_cards_migration_adds_the_flag_off_for_existing_cards_and_downgrades(tmp_path):
    db_file = tmp_path / "hidden.db"
    alembic(db_file, "upgrade", "0027_trophy_groups")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id, created_at) VALUES (1, '2026-01-01')")
        con.execute(
            "INSERT INTO igdb_games (igdb_id, name, raw_data, fetched_at) VALUES (7, 'Old', '{}', '2026-01-01')"
        )
        con.execute(
            "INSERT INTO board_columns (id, profile_id, name, position, created_at) VALUES (1, 1, 'Owned', 1, '2026-01-01')"
        )
        con.execute(
            "INSERT INTO board_cards (profile_id, igdb_id, column_id, position, notes, created_at, updated_at) VALUES (1, 7, 1, 1, '', '2026-01-01', '2026-01-01')"
        )
    alembic(db_file, "upgrade", "0028_hidden_cards")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT hidden FROM board_cards").fetchall() == [(0,)]
        con.execute("UPDATE board_cards SET hidden = 1")
    alembic(db_file, "downgrade", "0027_trophy_groups")
    with sqlite3.connect(db_file) as con:
        assert "hidden" not in [r[1] for r in con.execute("PRAGMA table_info(board_cards)")]
        assert con.execute("SELECT igdb_id FROM board_cards").fetchall() == [(7,)]


def test_the_service_credentials_migration_drops_igdb_rows_and_steam_api_keys(tmp_path):
    from app.security import decrypt_secret, encrypt_secret

    db_file = tmp_path / "service.db"
    alembic(db_file, "upgrade", "0031_nintendo")
    steam = encrypt_secret('{"api_key": "mine", "steam_id": "76561198000000000", "import_wishlist": false}')
    gog = encrypt_secret('{"refresh_token": "r"}')
    with sqlite3.connect(db_file) as con:
        for profile in (1, 2):
            con.execute(f"INSERT INTO profiles (id,created_at) VALUES ({profile},'2026-01-01')")
        rows = [
            (1, "igdb", encrypt_secret('{"client_id": "i", "client_secret": "s"}')),
            (1, "steam", steam),
            (1, "gog", gog),
            (2, "steam", "not-readable-with-this-key"),
        ]
        for profile, platform, payload in rows:
            con.execute(
                "INSERT INTO integration_credentials (profile_id,platform,encrypted_payload,updated_at)"
                " VALUES (?,?,?,'2026-01-01')",
                (profile, platform, payload),
            )
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        stored = {
            (p, pl): payload
            for p, pl, payload in con.execute(
                "SELECT profile_id, platform, encrypted_payload FROM integration_credentials"
            )
        }
    assert set(stored) == {(1, "steam"), (1, "gog"), (2, "steam")}
    assert json.loads(decrypt_secret(stored[(1, "steam")])) == {
        "steam_id": "76561198000000000",
        "import_wishlist": False,
    }
    assert stored[(1, "gog")] == gog
    assert stored[(2, "steam")] == "not-readable-with-this-key"
