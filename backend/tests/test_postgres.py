"""PostgreSQL specifics and the move of SQLite data (the SQLite file is only ever the source)."""

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from alembic import command
from app import migrate, migrate_to_postgres
from app.config import Settings
from app.database import Base, _engine_kwargs, use_utc
from app.models import BoardCard, BoardColumn, IGDBGame, IGDBQueryCache, Profile, SteamLibraryItem, SyncRun, User


def test_postgresql_urls_are_accepted_and_use_psycopg():
    assert Settings(database_url="postgresql://u:p@db/gs").database_url == "postgresql+psycopg://u:p@db/gs"
    assert Settings(database_url="postgres://u:p@db/gs").database_url == "postgresql+psycopg://u:p@db/gs"
    with pytest.raises(ValidationError):
        Settings(database_url="mysql://u:p@db/gs")
    with pytest.raises(ValidationError):
        Settings(database_url="sqlite:///gamestack.db")


def _seed_sqlite(path):
    source = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(source)
    with source.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO alembic_version VALUES (?)", (migrate_to_postgres.head_revision(),))
    with Session(source) as db:
        user = User(display_name="A", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
        db.add(user)
        db.flush()
        profile = Profile(user_id=user.id)
        db.add(profile)
        db.flush()
        column = BoardColumn(profile_id=profile.id, name="Owned", position=1024)
        db.add_all([column, IGDBGame(igdb_id=9, name="Nine", raw_data={"genres": [{"name": "RPG"}]})])
        db.flush()
        db.add_all(
            [
                BoardCard(
                    profile_id=profile.id,
                    igdb_id=9,
                    column_id=column.id,
                    position=1024,
                    notes="n",
                    finish_date=date(2026, 1, 2),
                    hidden=True,
                ),
                SteamLibraryItem(profile_id=profile.id, app_id="10", source_title="Ten", raw_data={"k": 1}),
                SyncRun(profile_id=profile.id, platform="steam", status="completed", summary={"a": 1}),
                SyncRun(profile_id=profile.id, platform="steam", status="completed", summary={}),
            ]
        )
        db.commit()
    source.dispose()


def test_moving_a_sqlite_database_keeps_ids_values_and_sequences(new_schema, tmp_path, monkeypatch, settings_env):
    sqlite_file = tmp_path / "source.db"
    _seed_sqlite(sqlite_file)
    schema_url = new_schema()
    settings_env(database_url=schema_url)
    target = create_engine(schema_url)
    monkeypatch.setattr(migrate_to_postgres, "engine", target)
    monkeypatch.setattr(migrate, "engine", target)
    monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)  # alembic.ini would mute loggers

    counts = migrate_to_postgres.move(sqlite_file)

    assert counts["sync_runs"] == 2 and counts["igdb_games"] == 1 and counts["board_cards"] == 1
    with Session(target) as db:
        assert [run.id for run in db.query(SyncRun).order_by(SyncRun.id)] == [1, 2]
        card = db.query(BoardCard).one()
        assert (card.hidden, card.finish_date, card.igdb_id) == (True, date(2026, 1, 2), 9)
        assert db.get(IGDBGame, 9).raw_data == {"genres": [{"name": "RPG"}]}
        db.add(SyncRun(profile_id=1, platform="steam", status="queued", summary={}))
        db.commit()
        assert db.query(SyncRun).order_by(SyncRun.id.desc()).first().id == 3
    with pytest.raises(SystemExit, match="not empty"):
        migrate_to_postgres.move(sqlite_file)
    target.dispose()


def test_the_igdb_query_cache_is_not_copied(new_schema, tmp_path, monkeypatch, settings_env):
    sqlite_file = tmp_path / "source.db"
    _seed_sqlite(sqlite_file)
    source = create_engine(f"sqlite:///{sqlite_file}")
    with Session(source) as db:
        db.add(IGDBQueryCache(cache_key="k", query_text="q", raw_data=[]))
        db.commit()
    source.dispose()
    schema_url = new_schema()
    settings_env(database_url=schema_url)
    target = create_engine(schema_url)
    monkeypatch.setattr(migrate_to_postgres, "engine", target)
    monkeypatch.setattr(migrate, "engine", target)
    monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)

    counts = migrate_to_postgres.move(sqlite_file)

    assert {"igdb_query_cache", "ephemeral_state"}.isdisjoint(counts) and counts["igdb_games"] == 1
    with Session(target) as db:
        assert db.query(IGDBQueryCache).count() == 0
    target.dispose()


def test_a_file_behind_head_is_upgraded_on_a_copy_and_the_original_is_not_changed(
    new_schema, tmp_path, monkeypatch, settings_env
):
    sqlite_file = tmp_path / "old.db"
    old_engine = create_engine(f"sqlite:///{sqlite_file}")
    with old_engine.begin() as conn:
        cfg = migrate_to_postgres.alembic_config()
        cfg.attributes["connection"] = conn
        monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)
        command.upgrade(cfg, "0032_service_credentials")
        conn.exec_driver_sql("INSERT INTO users (id, display_name, created_at) VALUES (1, 'A', '2026-01-01 00:00:00')")
        conn.exec_driver_sql("INSERT INTO profiles (id, user_id, created_at) VALUES (1, 1, '2026-01-01 00:00:00')")
    old_engine.dispose()
    bytes_before = sqlite_file.read_bytes()
    schema_url = new_schema()
    settings_env(database_url=schema_url)
    target = create_engine(schema_url)
    monkeypatch.setattr(migrate_to_postgres, "engine", target)
    monkeypatch.setattr(migrate, "engine", target)

    counts = migrate_to_postgres.move(sqlite_file)

    assert counts["users"] == 1 and counts["profiles"] == 1 and counts["xbox_accounts"] == 0
    with Session(target) as db:
        assert db.query(User).one().display_name == "A"
    assert migrate_to_postgres.file_revision(sqlite_file) == "0032_service_credentials"
    assert sqlite_file.read_bytes() == bytes_before
    assert [path.name for path in tmp_path.iterdir()] == ["old.db"]
    target.dispose()


def _source_connection(path):
    return create_engine(f"sqlite:///{path}").connect()


def test_a_file_at_0034_gets_the_resumable_sync_columns_and_its_active_runs_are_failed(
    new_schema, tmp_path, monkeypatch, settings_env
):
    sqlite_file = tmp_path / "old.db"
    old_engine = create_engine(f"sqlite:///{sqlite_file}")
    with old_engine.begin() as conn:
        cfg = migrate_to_postgres.alembic_config()
        cfg.attributes["connection"] = conn
        monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)
        command.upgrade(cfg, "0034_ephemeral_state")
        conn.exec_driver_sql("INSERT INTO profiles (id, created_at) VALUES (1, '2026-01-01 00:00:00')")
        for status in ("running", "completed"):
            conn.exec_driver_sql(
                "INSERT INTO sync_runs (profile_id, platform, status, started_at, summary) "
                f"VALUES (1, 'steam', '{status}', '2026-01-01 00:00:00', '{{}}')"
            )
    old_engine.dispose()
    schema_url = new_schema()
    settings_env(database_url=schema_url)
    target = create_engine(schema_url)
    monkeypatch.setattr(migrate_to_postgres, "engine", target)
    monkeypatch.setattr(migrate, "engine", target)

    migrate_to_postgres.move(sqlite_file)

    with Session(target) as db:
        runs = db.query(SyncRun).order_by(SyncRun.id).all()
        assert [(r.status, r.attempts, r.state) for r in runs] == [("failed", 0, {}), ("completed", 0, {})]
    target.dispose()


def test_the_move_lists_rows_with_a_missing_parent_and_values_that_are_too_long(tmp_path):
    sqlite_file = tmp_path / "source.db"
    _seed_sqlite(sqlite_file)
    with _source_connection(sqlite_file) as source:
        assert migrate_to_postgres.find_problems(source, Base.metadata.sorted_tables) == []
        source.exec_driver_sql("PRAGMA foreign_keys=OFF")
        source.exec_driver_sql("UPDATE board_cards SET column_id = 999")
        source.exec_driver_sql("UPDATE users SET display_name = :name", {"name": "x" * 101})
        problems = migrate_to_postgres.find_problems(source, Base.metadata.sorted_tables)
    assert "board_cards id 1: points to a row in board_columns that does not exist" in problems
    assert "users id 1: column display_name has 101 characters, the most PostgreSQL allows is 100" in problems
    with pytest.raises(SystemExit, match="Nothing was copied") as refused:
        migrate_to_postgres.refuse_problems(problems)
    assert "board_cards id 1" in str(refused.value)


def test_an_unreadable_sqlite_file_gets_a_plain_hint(tmp_path):
    sqlite_file = tmp_path / "source.db"
    sqlite_file.write_bytes(b"not a database" * 100)
    with _source_connection(sqlite_file) as source, pytest.raises(SystemExit, match="Copy the file to a folder"):
        migrate_to_postgres.open_snapshot(source)


def test_a_move_with_problems_copies_nothing(new_schema, tmp_path, monkeypatch, settings_env):
    sqlite_file = tmp_path / "source.db"
    _seed_sqlite(sqlite_file)
    source = create_engine(f"sqlite:///{sqlite_file}")
    with source.begin() as conn:
        conn.exec_driver_sql("UPDATE users SET display_name = :name", {"name": "x" * 101})
    source.dispose()
    schema_url = new_schema()
    settings_env(database_url=schema_url)
    target = create_engine(schema_url)
    monkeypatch.setattr(migrate_to_postgres, "engine", target)
    monkeypatch.setattr(migrate, "engine", target)
    monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)
    with pytest.raises(SystemExit, match="display_name has 101 characters"):
        migrate_to_postgres.move(sqlite_file)
    with Session(target) as db:
        assert db.query(User).count() == 0
    target.dispose()


def test_connections_use_utc_whatever_the_server_default_is(new_schema):
    url = make_url(new_schema()).update_query_dict({"options": "-c search_path=public -c timezone=Asia/Tokyo"})
    plain = create_engine(url)
    with plain.connect() as conn:
        assert conn.scalar(text("SHOW TIME ZONE")) == "Asia/Tokyo"
    plain.dispose()
    engine = use_utc(create_engine(url))
    with engine.connect() as conn:
        assert conn.scalar(text("SHOW TIME ZONE")) == "UTC"
        stamp = datetime(2026, 1, 1, 23, 30, tzinfo=timezone.utc)
        assert conn.scalar(text("SELECT CAST(:t AS timestamptz)"), {"t": stamp}) == stamp
        assert conn.scalar(text("SELECT extract(day FROM CAST(:t AS timestamptz))"), {"t": stamp}) == 1
    engine.dispose()


def test_serverless_engines_use_no_pool_and_no_prepared_statements(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    kwargs = _engine_kwargs(Settings())
    assert kwargs["poolclass"] is NullPool
    assert kwargs["connect_args"] == {"prepare_threshold": None, "connect_timeout": 10}
    assert "pool_pre_ping" not in kwargs


def test_other_engines_keep_the_pool_with_pre_ping(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    assert _engine_kwargs(Settings()) == {"pool_pre_ping": True, "pool_size": 10, "max_overflow": 70}


def test_the_migration_url_defaults_to_the_database_url(monkeypatch):
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    assert Settings(database_url="postgres://u:p@pool/gs").migration_database_url == "postgresql+psycopg://u:p@pool/gs"
    both = Settings(database_url="postgresql://u:p@pool/gs", migration_database_url="postgresql://u:p@direct/gs")
    assert both.migration_database_url == "postgresql+psycopg://u:p@direct/gs"
