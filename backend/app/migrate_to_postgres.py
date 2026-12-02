"""Copy a SQLite database into an empty PostgreSQL database. Run with: python -m app.migrate_to_postgres SQLITE_FILE

DATABASE_URL names the PostgreSQL target. A target without tables gets the current schema first. The SQLite file
must be at the newest revision (run `just migrate` against it first) and the target must have no rows. Ids are kept,
sequences continue after the highest id, and the row counts of every table are compared before the copy is committed.
The SQLite file is only read.
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Table, create_engine, func, inspect, select, text

from . import models  # noqa: F401  (registers tables on Base.metadata)
from .database import IS_SQLITE, Base, engine
from .migrate import BACKEND, migrate

BATCH_SIZE = 1000


def head_revision() -> str:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def row_count(conn: Connection, table: Table) -> int:
    return conn.scalar(select(func.count()).select_from(table))


def require_revision(conn: Connection, where: str) -> None:
    current = MigrationContext.configure(conn).get_current_revision()
    if current != head_revision():
        raise SystemExit(
            f"{where} is at revision {current}, not {head_revision()}. Run `just migrate` against it first."
        )


def copy_table(source: Connection, target: Connection, table: Table) -> int:
    rows = source.execute(select(table)).mappings()
    copied = 0
    while batch := rows.fetchmany(BATCH_SIZE):
        target.execute(table.insert(), [dict(row) for row in batch])
        copied += len(batch)
    return copied


def reset_sequence(target: Connection, table: Table) -> None:
    column = table.autoincrement_column
    if column is None:
        return
    target.execute(
        text(
            f"SELECT setval(pg_get_serial_sequence('{table.name}', '{column.name}'), "
            f"COALESCE(MAX({column.name}), 1), MAX({column.name}) IS NOT NULL) FROM {table.name}"
        )
    )


def move(sqlite_file: Path) -> dict[str, int]:
    if IS_SQLITE:
        raise SystemExit("DATABASE_URL must be the PostgreSQL target (postgresql+psycopg://...).")
    if not sqlite_file.is_file():
        raise SystemExit(f"No SQLite file at {sqlite_file}")
    if "alembic_version" not in inspect(engine).get_table_names():
        if inspect(engine).get_table_names():
            raise SystemExit("The PostgreSQL database has tables but no Gamestack schema; use an empty database.")
        migrate()
    source_engine = create_engine(f"sqlite:///file:{sqlite_file}?mode=ro&uri=true")
    tables = Base.metadata.sorted_tables
    counts: dict[str, int] = {}
    try:
        with source_engine.connect() as source, engine.begin() as target:
            require_revision(source, "The SQLite file")
            require_revision(target, "The PostgreSQL database")
            filled = [table.name for table in tables if row_count(target, table)]
            if filled:
                raise SystemExit(
                    f"The PostgreSQL database is not empty ({', '.join(filled)}). Use a new, empty database."
                )
            for table in tables:
                counts[table.name] = copy_table(source, target, table)
                reset_sequence(target, table)
            for table in tables:
                expected, found = row_count(source, table), row_count(target, table)
                if expected != found:
                    raise SystemExit(f"{table.name}: {expected} rows in SQLite, {found} copied. Nothing was committed.")
    finally:
        source_engine.dispose()
    return counts


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m app.migrate_to_postgres SQLITE_FILE")
    for name, count in move(Path(sys.argv[1])).items():
        print(f"{name}: {count}")
    print("Copied. Start Gamestack with the PostgreSQL DATABASE_URL.")
