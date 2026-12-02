"""Write a consistent copy of the SQLite database while the app runs. Run with: python -m app.backup [DEST]
PostgreSQL has no file to copy: use pg_dump or the cluster's backup tooling.

DEST defaults to `backups/gamestack-<timestamp>.db` next to the database file. Prints the path it wrote.
Every copy is checked with PRAGMA integrity_check and made readable by its owner only; with the default DEST only
the newest BACKUP_KEEP (default 14) are kept.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from .config import get_settings


def finish_copy(path: Path) -> None:
    """Make a freshly written database copy private and check it; a copy that fails the check is deleted.

    Raises SystemExit (so the command fails loudly) when SQLite reports any problem with the copy.
    """
    path.chmod(0o600)
    conn = sqlite3.connect(path)
    try:
        result = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    except sqlite3.DatabaseError as exc:
        result = [str(exc)]
    finally:
        conn.close()
    if result != ["ok"]:
        path.unlink(missing_ok=True)
        raise SystemExit(f"Backup {path} failed PRAGMA integrity_check and was deleted: {'; '.join(result[:5])}")


def keep_newest(paths: list[Path], keep: int) -> None:
    """Delete all but the `keep` most recently modified files."""
    for old in sorted(paths, key=lambda p: (p.stat().st_mtime, p.name), reverse=True)[keep:]:
        old.unlink(missing_ok=True)


def backup(dest: str | None = None) -> Path:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise SystemExit("This command copies a SQLite file. Back up PostgreSQL with pg_dump or the cluster's tooling.")
    if ":memory:" in url:
        raise SystemExit("DATABASE_URL must point at a SQLite file")
    source = Path(url.removeprefix("sqlite:///"))
    if not source.is_file():
        raise SystemExit(f"No database at {source}")
    folder = source.parent / "backups"
    target = Path(dest) if dest else folder / f"gamestack-{datetime.now():%Y%m%d-%H%M%S}.db"
    if target.exists():
        raise SystemExit(f"{target} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    if not dest:
        folder.chmod(0o700)
    src, dst = sqlite3.connect(source), sqlite3.connect(target)
    try:
        src.backup(dst)  # consistent even while the app is writing
    finally:
        dst.close()
        src.close()
    finish_copy(target)
    if not dest:
        keep_newest(list(folder.glob("gamestack-*.db")), get_settings().backup_keep)
    return target


if __name__ == "__main__":
    print(backup(sys.argv[1] if len(sys.argv) > 1 else None))
