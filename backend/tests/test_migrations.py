"""Migrations: the upgraded schema equals the models, every downgrade runs, and the data migrations keep data."""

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
        me = Profile(name="Me", name_key="me")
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


def test_upgrade_gives_existing_data_to_one_profile_named_me(tmp_path):
    db_file = _legacy_db(tmp_path, with_data=True)
    with sqlite3.connect(db_file) as con:
        (me,) = con.execute("SELECT id FROM profiles WHERE name = 'Me'").fetchone()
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


def test_migration_0020_keeps_profiles_unowned_and_every_reference_intact(tmp_path):
    db_file = tmp_path / "accounts.db"
    alembic(db_file, "upgrade", "0019_card_target")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Me', 'me', '2026-01-01')")
        con.execute(
            "INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (1, 'Owned', 1, '2026-01-01')"
        )
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT name, user_id FROM profiles").fetchall() == [("Me", None)]
        assert con.execute("SELECT profile_id FROM board_columns").fetchall() == [(1,)]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert {row[2] for row in con.execute("PRAGMA foreign_key_list(board_columns)")} == {"profiles"}
        # The same name may now belong to two users, but not twice to one.
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('a', '2026-01-01')")
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('b', '2026-01-01')")
        for uid in (1, 2):
            con.execute(
                f"INSERT INTO profiles (user_id, name, name_key, created_at) VALUES ({uid}, 'Me', 'me', '2026-01-01')"
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'ME', 'me', '2026-01-01')"
            )


def _db_at_0020(tmp_path):
    db_file = tmp_path / "linked.db"
    alembic(db_file, "upgrade", "0020_accounts")
    with sqlite3.connect(db_file) as con:
        con.execute(
            "INSERT INTO users (discord_id, username, avatar, created_at, last_login_at) "
            "VALUES ('111', 'alice', 'abc', '2026-01-01', '2026-02-01'), ('222', 'bob', NULL, '2026-01-02', NULL)"
        )
        con.execute("INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (2, 'Bob', 'bob', '2026-01-02')")
        con.execute(
            "INSERT INTO sessions (user_id, token_hash, created_at, expires_at, last_seen_at) "
            "VALUES (2, 'h', '2026-01-02', '2099-01-01', '2026-01-02')"
        )
    return db_file


def test_migration_0021_moves_discord_ids_to_linked_accounts_and_keeps_everything_else(tmp_path):
    db_file = _db_at_0020(tmp_path)
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute(
            "SELECT id, display_name, avatar_url, created_at, last_login_at FROM users ORDER BY id"
        ).fetchall() == [
            (1, "alice", "https://cdn.discordapp.com/avatars/111/abc.png?size=64", "2026-01-01", "2026-02-01"),
            (2, "bob", None, "2026-01-02", None),
        ]
        assert con.execute(
            "SELECT user_id, discord_id, username, avatar, linked_at FROM discord_accounts ORDER BY user_id"
        ).fetchall() == [(1, "111", "alice", "abc", "2026-01-01"), (2, "222", "bob", None, "2026-01-02")]
        assert con.execute("SELECT COUNT(*) FROM steam_accounts").fetchone() == (0,)
        assert con.execute("SELECT name, user_id FROM profiles").fetchall() == [("Bob", 2)]
        assert con.execute("SELECT user_id, token_hash FROM sessions").fetchall() == [(2, "h")]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert "discord_id" not in {row[1] for row in con.execute("PRAGMA table_info(users)")}
        # At most one account per provider per user, and an identity belongs to one user.
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO discord_accounts VALUES (3, 1, '333', 'x', NULL, '2026-01-01')")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO discord_accounts VALUES (3, 3, '111', 'x', NULL, '2026-01-01')")
        con.execute("INSERT INTO steam_accounts VALUES (1, 1, '76561198000000001', 'p', NULL, '2026-01-01')")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO steam_accounts VALUES (2, 2, '76561198000000001', 'p', NULL, '2026-01-01')")
        con.commit()
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("DELETE FROM users WHERE id = 1")  # the linked accounts go with the user
        assert con.execute("SELECT COUNT(*) FROM steam_accounts").fetchone() == (0,)
    assert schema(create_engine(f"sqlite:///{db_file}")) == model_schema()


def test_migration_0022_drops_is_admin_and_downgrade_restores_it_empty(tmp_path):
    db_file = _db_at_0020(tmp_path)
    alembic(db_file, "upgrade", "0021_linked_accounts")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT is_admin FROM users ORDER BY id").fetchall() == [(1,), (0,)]
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert "is_admin" not in {row[1] for row in con.execute("PRAGMA table_info(users)")}
    alembic(db_file, "downgrade", "0021_linked_accounts")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT is_admin FROM users ORDER BY id").fetchall() == [(0,), (0,)]


def test_migration_0021_downgrades_when_nothing_would_be_lost_and_otherwise_refuses(tmp_path):
    db_file = _db_at_0020(tmp_path)
    alembic(db_file, "upgrade", "head")
    alembic(db_file, "downgrade", "0020_accounts")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT id, discord_id, username, avatar FROM users ORDER BY id").fetchall() == [
            (1, "111", "alice", "abc"),
            (2, "222", "bob", None),
        ]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:  # a Steam-only account cannot be expressed before 0021
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('steamer', '2026-03-01')")
        con.execute("INSERT INTO steam_accounts VALUES (1, 3, '76561198000000001', 'p', NULL, '2026-03-01')")
    with pytest.raises(RuntimeError, match="Cannot downgrade past 0021"):
        alembic(db_file, "downgrade", "0020_accounts")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT COUNT(*) FROM users").fetchone() == (3,)  # refused before changing anything
        con.execute("DELETE FROM steam_accounts")  # a linked Steam account alone is lossy too
        con.execute("INSERT INTO steam_accounts VALUES (2, 1, '76561198000000002', 'p', NULL, '2026-03-01')")
        con.execute("DELETE FROM users WHERE id = 3")
    with pytest.raises(RuntimeError, match="1 linked Steam"):
        alembic(db_file, "downgrade", "0020_accounts")
