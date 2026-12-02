"""Copy an old SQLite file into an empty PostgreSQL database. Run with: python -m app.migrate_to_postgres SQLITE_FILE
SQLite is read here only.

DATABASE_URL names the PostgreSQL target. A target without tables gets the current schema first. The SQLite file
must be at the newest revision and the target must have no rows. Ids are kept,
sequences continue after the highest id, and the row counts of every table are compared before the copy is committed.
The SQLite file is only read, in one transaction, so every table comes from the same moment. Before anything is copied,
rows that point to a missing parent row and values longer than their PostgreSQL column are listed and the move refuses.
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, String, Table, create_engine, func, inspect, select, text
from sqlalchemy.exc import DatabaseError

from . import models  # noqa: F401  (registers tables on Base.metadata)
from .database import Base, engine
from .migrate import BACKEND, migrate

BATCH_SIZE = 1000
MAX_REPORTED_PROBLEMS = 20


def head_revision() -> str:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


def row_count(conn: Connection, table: Table) -> int:
    return conn.scalar(select(func.count()).select_from(table))


def require_revision(conn: Connection, where: str, fix: str) -> None:
    current = MigrationContext.configure(conn).get_current_revision()
    if current != head_revision():
        raise SystemExit(f"{where} is at revision {current}, not {head_revision()}. {fix}")


def row_label(source: Connection, table: Table, rowid: int | None) -> str:
    key = [column.name for column in table.primary_key.columns]
    if rowid is None or not key:
        return f"{table.name} (row {rowid})"
    values = source.execute(text(f"SELECT {', '.join(key)} FROM {table.name} WHERE rowid = :rowid"), {"rowid": rowid})
    found = values.first()
    return f"{table.name} {', '.join(f'{name} {value}' for name, value in zip(key, found or [rowid]))}"


def find_problems(source: Connection, tables: list[Table]) -> list[str]:
    tables_by_name = {table.name: table for table in tables}
    problems = [
        f"{row_label(source, tables_by_name[table], rowid)}: points to a row in {parent} that does not exist"
        for table, rowid, parent, _ in source.exec_driver_sql("PRAGMA foreign_key_check")
    ]
    for table in tables:
        key = ", ".join(column.name for column in table.primary_key.columns)
        for column in table.columns:
            if not isinstance(column.type, String) or column.type.length is None:
                continue
            size = f"length({column.name})"
            too_long = source.exec_driver_sql(
                f"SELECT {key}, {size} FROM {table.name} WHERE {size} > {column.type.length}"
            )
            problems += [
                f"{table.name} {', '.join(f'{name} {value}' for name, value in zip(key.split(', '), found))}: "
                f"column {column.name} has {found[-1]} characters, the most PostgreSQL allows is {column.type.length}"
                for found in too_long
            ]
    return problems


def refuse_problems(problems: list[str]) -> None:
    if not problems:
        return
    shown = problems[:MAX_REPORTED_PROBLEMS]
    more = len(problems) - len(shown)
    raise SystemExit(
        "The SQLite file has problems. Nothing was copied and no data was changed. Fix them and run again:\n- "
        + "\n- ".join(shown)
        + (f"\n- and {more} more" if more else "")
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


def open_snapshot(source: Connection) -> None:
    try:
        source.exec_driver_sql("BEGIN")
        source.exec_driver_sql("SELECT count(*) FROM sqlite_master").close()
    except DatabaseError as error:
        raise SystemExit(
            f"Cannot open the SQLite file read-only ({error.orig}). SQLite in WAL mode needs a readable file and a "
            "writable folder. Copy the file to a folder you can write to and run the command on that copy."
        ) from error


def move(sqlite_file: Path) -> dict[str, int]:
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
            open_snapshot(source)
            require_revision(
                source,
                "The SQLite file",
                "Start the Gamestack version that used the file once to migrate it, then run this again.",
            )
            require_revision(target, "The PostgreSQL database", "Run `just migrate` first.")
            filled = [table.name for table in tables if row_count(target, table)]
            if filled:
                raise SystemExit(
                    f"The PostgreSQL database is not empty ({', '.join(filled)}). Use a new, empty database."
                )
            refuse_problems(find_problems(source, tables))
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
