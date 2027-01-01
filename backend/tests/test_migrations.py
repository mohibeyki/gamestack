import json

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import Base
from app.models import BoardCard, BoardColumn, IGDBGame, Profile
from tests.helpers import alembic, column_names, raw, table_exists


def schema(engine):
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


def schema_at(url):
    engine = create_engine(url)
    try:
        return schema(engine)
    finally:
        engine.dispose()


def referred_tables(url, table):
    engine = create_engine(url)
    try:
        return {fk["referred_table"] for fk in inspect(engine).get_foreign_keys(table)}
    finally:
        engine.dispose()


def model_schema(url):
    engine = create_engine(url)
    try:
        Base.metadata.create_all(engine)
    finally:
        engine.dispose()
    return schema_at(url)


def test_upgrading_to_head_builds_exactly_the_schema_of_the_models(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "head")
    migrated, expected = schema_at(url), model_schema(new_schema())
    assert migrated.keys() == expected.keys()
    for table in expected:
        assert migrated[table] == expected[table], table


def test_downgrading_to_the_profiles_migration_and_upgrading_again_restores_the_schema(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "head")
    engine = create_engine(url)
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

    alembic(url, "downgrade", "0004_profiles")
    with raw(url) as con:
        assert con.execute("SELECT igdb_id, notes FROM board_cards").fetchall() == [(5, "keep me")]
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (1,)

    alembic(url, "upgrade", "head")
    assert schema_at(url) == model_schema(new_schema())


def test_the_single_user_migrations_downgrade_to_nothing(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0003_user_rating_1_to_5")
    alembic(url, "downgrade", "base")
    engine = create_engine(url)
    try:
        assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    finally:
        engine.dispose()


def _legacy_db(new_schema, with_data):
    url = new_schema()
    alembic(url, "upgrade", "0003_user_rating_1_to_5")
    if with_data:
        with raw(url) as con:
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
    alembic(url, "upgrade", "head")
    return url


def test_upgrade_gives_existing_data_to_one_profile(new_schema):
    url = _legacy_db(new_schema, with_data=True)
    with raw(url) as con:
        (me,) = con.execute("SELECT id FROM profiles").fetchone()
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (1,)
        assert con.execute("SELECT profile_id, notes, user_rating FROM board_cards").fetchall() == [(me, "keep me", 4)]
        assert con.execute("SELECT profile_id FROM board_columns WHERE id=9").fetchone() == (me,)
        assert con.execute("SELECT profile_id, app_id FROM steam_library_items").fetchall() == [(me, "10")]
        assert con.execute("SELECT profile_id, platform FROM integration_credentials").fetchall() == [(me, "steam")]
    assert referred_tables(url, "board_cards") == {"profiles", "igdb_games", "board_columns"}


def test_upgrade_of_an_empty_database_creates_no_profile(new_schema):
    url = _legacy_db(new_schema, with_data=False)
    with raw(url) as con:
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (0,)


def test_migration_0006_marks_existing_items_as_played(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0005_psn_library")
    with raw(url) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO psn_library_items (profile_id,title_id,source_title,platforms,app_type,raw_data,"
            "first_seen_at,last_seen_at,updated_at) VALUES (1,'concept:1','X','PS5','game','{}',"
            "'2026-01-01','2026-01-01','2026-01-01')"
        )
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        assert con.execute("SELECT sources, ps_plus, platinum FROM psn_library_items").fetchone() == (
            "played",
            False,
            False,
        )


def test_games_dropped_for_a_word_in_their_name_are_listed_again(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0037_app_access")
    rows = [
        ("1", "Avatar: Frontiers of Pandora", "{}"),
        ("2", "Theme Park (PS4)", "{}"),
        ("3", "Kratos Avatar (PS4)", "{}"),
        ("4", "Some Game Demo", "{}"),
        ("5", "Theme Player", '{"titles": [{"category": "ps4_nongame_mini_app"}]}'),
        ("6", "FIFA 22 Trial PS4™ & PS5™", "{}"),
        ("7", "Kratos Avatar PS4 & PS5", "{}"),
        ("8", "EA SPORTS FC 24 Trial (PS4/PS5)", "{}"),
    ]
    with raw(url) as con:
        con.execute("INSERT INTO users (id,display_name,created_at) VALUES (1,'a','2026-01-01')")
        con.execute("INSERT INTO profiles (id,user_id,created_at) VALUES (1,1,'2026-01-01')")
        for title_id, title, data in rows:
            con.execute(
                "INSERT INTO psn_library_items (profile_id,title_id,source_title,platforms,app_type,raw_data,"
                f"first_seen_at,last_seen_at,updated_at) VALUES (1,'{title_id}','{title}','PS4','other','{data}',"
                "'2026-01-01','2026-01-01','2026-01-01')"
            )
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        listed = con.execute("SELECT title_id FROM psn_library_items WHERE app_type='game' ORDER BY 1").fetchall()
    assert listed == [("1",), ("2",)]


def test_upgraded_installs_are_queued_for_an_achievements_backfill(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0010_achievements")
    with raw(url) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO steam_library_items (profile_id,app_id,source_title,playtime_forever,achievements_playtime,"
            "app_type,first_seen_at,last_seen_at,updated_at,achievements_earned,achievements_total,raw_data) VALUES (1,'10','Hades',60,60,'game','2026-01-01','2026-01-01','2026-01-01',2,4,'{}')"
        )
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        assert con.execute("SELECT achievements_playtime, achievements_earned FROM steam_library_items").fetchone() == (
            None,
            2,
        )


def test_the_accounts_migration_keeps_the_head_id_of_the_unreleased_chain():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from app.migrate import BACKEND

    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    accounts = script.get_revision("0022_admins_from_env")
    assert accounts.down_revision == "0019_card_target"
    ids = [rev.revision for rev in script.walk_revisions()]
    assert not [i for i in ids if i.startswith(("0020", "0021"))]
    assert script.get_current_head() == "0038_psn_dropped_games"


def test_accounts_migration_from_0019_keeps_profiles_and_their_data(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0019_card_target")
    with raw(url) as con:
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Me', 'me', '2026-01-01')")
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Sam', 'sam', '2026-01-01')")
        con.execute(
            "INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (1, 'Owned', 1, '2026-01-01')"
        )
    alembic(url, "upgrade", "0022_admins_from_env")
    with raw(url) as con:
        assert con.execute("SELECT name, user_id FROM profiles ORDER BY id").fetchall() == [("Me", None), ("Sam", None)]
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('a', '2026-01-01')")
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('b', '2026-01-01')")

        con.execute("INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'X', 'x', '2026-01-01')")
    with pytest.raises(IntegrityError):
        with raw(url) as con:
            con.execute("INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'x', 'x', '2026-01-01')")
    with raw(url) as con:
        con.execute("DELETE FROM profiles WHERE user_id = 1")
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        assert con.execute("SELECT id, user_id FROM profiles ORDER BY id").fetchall() == [(1, None), (2, None)]
        assert con.execute("SELECT profile_id FROM board_columns WHERE name != 'Playing'").fetchall() == [(1,)]
    assert referred_tables(url, "board_columns") == {"profiles"}
    assert column_names(url, "profiles") == {
        "id",
        "user_id",
        "created_at",
        "goal_finished_per_year",
        "goal_platinums_per_year",
    }
    assert schema_at(url) == model_schema(new_schema())


def test_a_database_at_the_old_head_keeps_its_users_and_loses_only_the_names(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0022_admins_from_env")
    with raw(url) as con:
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('alice', '2026-01-01')")
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('bob', '2026-01-01')")
        con.execute("INSERT INTO discord_accounts VALUES (1, 1, '111', 'alice', NULL, '2026-01-01')")
        con.execute(
            "INSERT INTO sessions (user_id, token_hash, created_at, expires_at, last_seen_at) "
            "VALUES (1, 'h', '2026-01-02', '2099-01-01', '2026-01-02')"
        )
        con.execute(
            "INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, 'Alice', 'alice', '2026-01-01')"
        )
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Old', 'old', '2026-01-01')")
        con.execute("INSERT INTO profiles (name, name_key, created_at) VALUES ('Older', 'older', '2026-01-01')")
        con.execute(
            "INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (1, 'A', 1, '2026-01-01')"
        )
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        assert con.execute("SELECT id, user_id FROM profiles ORDER BY id").fetchall() == [(1, 1), (2, None), (3, None)]
        assert con.execute("SELECT display_name FROM users ORDER BY id").fetchall() == [("alice",), ("bob",)]
        assert con.execute("SELECT user_id, token_hash FROM sessions").fetchall() == [(1, "h")]
        assert con.execute("SELECT profile_id FROM board_columns WHERE name != 'Playing'").fetchall() == [(1,)]
    with pytest.raises(IntegrityError):
        with raw(url) as con:
            con.execute("INSERT INTO profiles (user_id, created_at) VALUES (1, '2026-01-01')")


def test_one_profile_per_account_refuses_to_upgrade_when_a_user_has_several(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0022_admins_from_env")
    with raw(url) as con:
        con.execute("INSERT INTO users (display_name, created_at) VALUES ('alice', '2026-01-01')")
        for name in ("One", "Two", "Three"):
            con.execute(
                "INSERT INTO profiles (user_id, name, name_key, created_at) VALUES (1, ?, ?, '2026-01-01')",
                (name, name.lower()),
            )
    with pytest.raises(RuntimeError, match=r"user 1 owns profiles 1, 2, 3"):
        alembic(url, "upgrade", "head")
    with raw(url) as con:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone() == ("0022_admins_from_env",)
        assert con.execute("SELECT COUNT(*) FROM profiles").fetchone() == (3,)
        con.execute("UPDATE profiles SET user_id = NULL WHERE id > 1")
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        assert con.execute("SELECT id, user_id FROM profiles ORDER BY id").fetchall() == [(1, 1), (2, None), (3, None)]


def _boards_at_0024(new_schema, boards):
    url = new_schema()
    alembic(url, "upgrade", "0024_sync_progress")
    with raw(url) as con:
        for index, columns in enumerate(boards, 1):
            con.execute("INSERT INTO profiles (id, created_at) VALUES (?, '2026-01-01')", (index,))
            for name, position in columns:
                con.execute(
                    "INSERT INTO board_columns (profile_id, name, position, created_at) VALUES (?,?,?,'2026-01-01')",
                    (index, name, position),
                )
    return url


def _names(url, profile_id):
    with raw(url) as con:
        return con.execute(
            "SELECT name, position FROM board_columns WHERE profile_id=? ORDER BY position", (profile_id,)
        ).fetchall()


OLD_BOARD = [("Wishlist", 1024), ("Owned", 2048), ("Playlist", 3072), ("Finished", 4096)]


def test_playing_status_is_added_once_after_owned_and_later_positions_shift(new_schema):
    url = _boards_at_0024(new_schema, [OLD_BOARD])
    alembic(url, "upgrade", "head")
    assert _names(url, 1) == [
        ("Wishlist", 1024), ("Owned", 2048), ("Playing", 3072), ("Playlist", 4096), ("Finished", 5120),
    ]  # fmt: skip


def test_playing_status_leaves_boards_that_already_have_one_alone_in_any_case(new_schema):
    custom = [("Owned", 1024), (" playing ", 2048), ("Finished", 3072)]
    url = _boards_at_0024(new_schema, [custom, OLD_BOARD])
    alembic(url, "upgrade", "head")
    assert _names(url, 1) == custom
    assert [n for n, _ in _names(url, 2)].count("Playing") == 1


def test_playing_status_goes_last_on_a_board_without_owned_and_is_idempotent(new_schema):
    url = _boards_at_0024(new_schema, [[("Backlog", 1024), ("Done", 2048)]])
    alembic(url, "upgrade", "head")
    assert _names(url, 1) == [("Backlog", 1024), ("Done", 2048), ("Playing", 3072)]
    alembic(url, "downgrade", "0024_sync_progress")
    alembic(url, "upgrade", "head")
    assert [n for n, _ in _names(url, 1)].count("Playing") == 1


def test_playing_status_downgrade_removes_it_only_when_empty(new_schema):
    url = _boards_at_0024(new_schema, [OLD_BOARD, OLD_BOARD])
    alembic(url, "upgrade", "head")
    with raw(url) as con:
        playing = con.execute("SELECT id FROM board_columns WHERE profile_id=2 AND name='Playing'").fetchone()[0]
        con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (5,'G','{}','2026-01-01')")
        con.execute(
            "INSERT INTO board_cards (profile_id,igdb_id,column_id,position,notes,created_at,updated_at)"
            " VALUES (2,5,?,1024,'','2026-01-01','2026-01-01')",
            (playing,),
        )
    alembic(url, "downgrade", "0024_sync_progress")
    assert [n for n, _ in _names(url, 1)] == ["Wishlist", "Owned", "Playlist", "Finished"]
    assert "Playing" in [n for n, _ in _names(url, 2)]


def test_new_libraries_start_with_a_playing_status_after_owned(client):
    board = client.get("/api/v1/board").json()
    names = [c["name"] for c in sorted(board["columns"], key=lambda c: c["position"])]
    assert names == ["Wishlist", "Owned", "Playing", "Playlist", "Finished", "Completed", "Gave up", "Not gonna bother"]


def test_trophy_groups_migration_creates_the_table_and_downgrades(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0026_psn_accounts")
    alembic(url, "upgrade", "0027_trophy_groups")
    with raw(url) as con:
        con.execute("INSERT INTO trophy_groups VALUES ('NPWR1_00', '001', 'Extra Pack', NULL)")
        assert con.execute("SELECT name FROM trophy_groups").fetchall() == [("Extra Pack",)]
    alembic(url, "downgrade", "0026_psn_accounts")
    assert not table_exists(url, "trophy_groups")


def test_hidden_cards_migration_adds_the_flag_off_for_existing_cards_and_downgrades(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0027_trophy_groups")
    with raw(url) as con:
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
    alembic(url, "upgrade", "0028_hidden_cards")
    with raw(url) as con:
        assert con.execute("SELECT hidden FROM board_cards").fetchall() == [(False,)]
        con.execute("UPDATE board_cards SET hidden = true")
    alembic(url, "downgrade", "0027_trophy_groups")
    assert "hidden" not in column_names(url, "board_cards")
    with raw(url) as con:
        assert con.execute("SELECT igdb_id FROM board_cards").fetchall() == [(7,)]


def test_the_service_credentials_migration_drops_igdb_rows_and_steam_api_keys(new_schema):
    from app.security import decrypt_secret, encrypt_secret

    url = new_schema()
    alembic(url, "upgrade", "0031_nintendo")
    steam = encrypt_secret('{"api_key": "mine", "steam_id": "76561198000000000", "import_wishlist": false}')
    gog = encrypt_secret('{"refresh_token": "r"}')
    with raw(url) as con:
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
    alembic(url, "upgrade", "head")
    with raw(url) as con:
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
