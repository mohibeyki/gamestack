"""PostgreSQL specifics. The schema and data-move tests run only with TEST_DATABASE_URL (see docs/DEVELOPMENT.md)."""

import uuid
from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import backup, migrate, migrate_to_postgres
from app.config import Settings
from app.database import Base
from app.models import BoardCard, BoardColumn, IGDBGame, Profile, SteamLibraryItem, SyncRun, User
from tests.conftest import POSTGRES_URL
from tests.helpers import alembic
from tests.test_migrations import schema

needs_postgres = pytest.mark.skipif(not POSTGRES_URL, reason="TEST_DATABASE_URL is not set")


def test_postgresql_urls_are_accepted_and_use_psycopg():
    assert Settings(database_url="postgresql://u:p@db/gs").database_url == "postgresql+psycopg://u:p@db/gs"
    assert Settings(database_url="postgres://u:p@db/gs").database_url == "postgresql+psycopg://u:p@db/gs"
    with pytest.raises(ValidationError):
        Settings(database_url="mysql://u:p@db/gs")


def test_backup_refuses_postgresql(settings_env):
    settings_env(database_url="postgresql+psycopg://u:p@db/gs")
    with pytest.raises(SystemExit, match="pg_dump"):
        backup.backup()


@pytest.fixture
def new_schema():
    """Makes new, empty PostgreSQL schemas and returns a URL into each; they are dropped afterwards."""
    base = make_url(POSTGRES_URL)
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    names = []

    def make() -> str:
        names.append(f"gamestack_extra_{uuid.uuid4().hex[:10]}")
        with admin.connect() as conn:
            conn.execute(text(f"CREATE SCHEMA {names[-1]}"))
        return base.update_query_dict({"options": f"-c search_path={names[-1]}"}).render_as_string(hide_password=False)

    yield make
    with admin.connect() as conn:
        for name in names:
            conn.execute(text(f"DROP SCHEMA {name} CASCADE"))
    admin.dispose()


@needs_postgres
def test_the_migration_chain_builds_the_schema_of_the_models_on_postgresql(new_schema):
    migrated_url, created_url = new_schema(), new_schema()
    alembic(migrated_url, "upgrade", "head")
    migrated, created = create_engine(migrated_url), create_engine(created_url)
    Base.metadata.create_all(created)
    got, want = schema(migrated), schema(created)
    migrated.dispose()
    created.dispose()
    assert got.keys() == want.keys()
    for table in want:
        assert got[table] == want[table], table


def _seed_sqlite(path):
    url = f"sqlite:///{path}"
    alembic(path, "upgrade", "head")
    source = create_engine(url)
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


@needs_postgres
def test_moving_a_sqlite_database_keeps_ids_values_and_sequences(new_schema, tmp_path, monkeypatch, settings_env):
    sqlite_file = tmp_path / "source.db"
    _seed_sqlite(sqlite_file)
    schema_url = new_schema()
    settings_env(database_url=schema_url)
    target = create_engine(schema_url)
    monkeypatch.setattr(migrate_to_postgres, "engine", target)
    monkeypatch.setattr(migrate_to_postgres, "IS_SQLITE", False)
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
