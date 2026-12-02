from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()
url = make_url(settings.database_url)
IS_SQLITE = url.get_backend_name() == "sqlite"

if IS_SQLITE:
    if url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

    @event.listens_for(engine, "connect")
    def _configure_sqlite(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        # Several users read while a sync writes: WAL avoids readers blocking on the writer.
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

else:
    # Timestamps are UTC; extract(year ...) and friends use the session time zone.
    options = " ".join(filter(None, [url.query.get("options"), "-c timezone=UTC"]))
    engine = create_engine(url.update_query_dict({"options": options}), pool_pre_ping=True)


def upsert(db: Session, model, values: dict, key: str):
    """Insert `values`, or update the row with the same `key` column; one statement, so a concurrent insert is safe."""
    insert = sqlite_insert if IS_SQLITE else postgresql_insert
    statement = insert(model).values(values)
    return db.execute(
        statement.on_conflict_do_update(index_elements=[key], set_={k: v for k, v in values.items() if k != key})
    )


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
