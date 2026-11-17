"""Bring the database to the current schema. Run with: python -m app.migrate

* Empty database  -> create the current schema and stamp it as up to date.
* Existing database -> run the Alembic migrations (this is what upgrades single-user data).
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from sqlalchemy import inspect

from alembic import command

from . import models  # noqa: F401  (registers tables on Base.metadata)
from .database import Base, engine

BACKEND = Path(__file__).resolve().parents[1]


def migrate() -> None:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    tables = set(inspect(engine).get_table_names())
    if not tables - {"alembic_version"} and "alembic_version" not in tables:
        Base.metadata.create_all(engine)
        command.stamp(cfg, "head")
    else:
        command.upgrade(cfg, "head")


if __name__ == "__main__":
    migrate()
