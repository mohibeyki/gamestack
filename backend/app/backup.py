"""Write a consistent copy of the database while the app runs. Run with: python -m app.backup [DEST]

DEST defaults to `backups/gamestack-<timestamp>.db` next to the database file. Prints the path it wrote.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from .config import get_settings


def backup(dest: str | None = None) -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///") or ":memory:" in url:
        raise SystemExit("DATABASE_URL must point at a SQLite file")
    source = Path(url.removeprefix("sqlite:///"))
    if not source.is_file():
        raise SystemExit(f"No database at {source}")
    target = Path(dest) if dest else source.parent / "backups" / f"gamestack-{datetime.now():%Y%m%d-%H%M%S}.db"
    if target.exists():
        raise SystemExit(f"{target} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    src, dst = sqlite3.connect(source), sqlite3.connect(target)
    try:
        src.backup(dst)  # consistent even while the app is writing
    finally:
        dst.close()
        src.close()
    return target


if __name__ == "__main__":
    print(backup(sys.argv[1] if len(sys.argv) > 1 else None))
