"""Bring the database to the current schema. Run with: python -m app.migrate

* Empty database  -> create the current schema and stamp it as up to date.
* Existing database -> run the Alembic migrations (this is what upgrades single-user data). If it is behind
  the newest revision, a consistent copy is first written next to it as `<file>.bak-<current revision>`
  (private and integrity checked; the newest three are kept). It is never overwritten, so a failed
  half-migration cannot replace the good copy.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from alembic import command

from . import models  # noqa: F401  (registers tables on Base.metadata)
from .backup import finish_copy, keep_newest
from .database import Base, engine

BACKEND = Path(__file__).resolve().parents[1]
KEEP_PRE_UPGRADE = 3  # `<file>.bak-<revision>` copies kept; older ones are deleted


def backup_before_upgrade(cfg: Config, db_engine=engine) -> Path | None:
    """Copy a SQLite database file to `<file>.bak-<revision>` if it is behind head. Returns the copy, or None.

    An existing copy is left alone: it was taken from the same revision, and a rerun after a failed upgrade
    would otherwise copy the half-migrated file over it.
    """
    name = db_engine.url.database
    if db_engine.dialect.name != "sqlite" or not name or name == ":memory:" or not Path(name).is_file():
        return None
    with db_engine.connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
    if current == ScriptDirectory.from_config(cfg).get_current_head():
        return None
    backup = Path(f"{name}.bak-{current or 'none'}")
    if backup.exists():
        return backup
    copy = sqlite3.connect(name)
    try:
        copy.execute("VACUUM INTO ?", (str(backup),))
    finally:
        copy.close()
    finish_copy(backup)
    keep_newest(list(backup.parent.glob(f"{Path(name).name}.bak-*")), KEEP_PRE_UPGRADE)
    print(f"Backed up the database to {backup} before upgrading it")
    return backup


def migrate() -> None:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    tables = set(inspect(engine).get_table_names())
    if not tables - {"alembic_version"} and "alembic_version" not in tables:
        Base.metadata.create_all(engine)
        command.stamp(cfg, "head")
    else:
        backup_before_upgrade(cfg)
        command.upgrade(cfg, "head")


if __name__ == "__main__":
    migrate()
