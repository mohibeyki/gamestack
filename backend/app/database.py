from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


def use_utc(target_engine):
    """Timestamps are UTC; extract(year ...) and friends use the session time zone. A `connect` event works behind
    PgBouncer, which refuses the libpq `options` parameter."""

    @event.listens_for(target_engine, "connect")
    def _set_utc(connection, _record):
        with connection.cursor() as cursor:
            cursor.execute("SET TIME ZONE 'UTC'")
        connection.commit()

    return target_engine


engine = use_utc(create_engine(get_settings().database_url, pool_pre_ping=True))


def upsert(db: Session, model, values: dict, key: str):
    """Insert `values`, or update the row with the same `key` column; one statement, so a concurrent insert is safe."""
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
