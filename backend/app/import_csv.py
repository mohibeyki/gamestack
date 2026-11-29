"""One-off import of a CSV of games (with an igdb_id column) into a profile (an account's library).

    cd backend && ../.venv/bin/python -m app.import_csv PATH --profile ID [--status STATUS] [--dry-run]

Each row is added by IGDB ID the same way the app does it (metadata is fetched and cached from IGDB, so
the profile needs IGDB credentials). Games already in the profile's library are left where they are, and
rows without an igdb_id are skipped, so running it twice adds nothing the second time. --dry-run reports
what would happen without writing or contacting IGDB.

A `hidden` column (true) hides the added game, as in an export.

Without --status, each row goes to the status named in its `status` column (as in a Gamestack CSV export);
an unknown or empty status is an error reported before anything is added.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .board import ensure_card, is_dlc
from .database import SessionLocal
from .igdb import IGDBError, add_game_by_id
from .models import BoardCard, BoardColumn, Profile, User


class CSVImportError(Exception):
    """A problem with the arguments or the file, reported without a traceback."""


@dataclass
class Summary:
    added: list[str] = field(default_factory=list)
    existing: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def read_rows(path: Path) -> list[dict[str, str]]:
    try:
        with path.open(newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or "igdb_id" not in reader.fieldnames:
                raise CSVImportError(f"{path} has no igdb_id column")
            return list(reader)
    except OSError as exc:
        raise CSVImportError(f"Cannot read {path}: {exc.strerror or exc}") from exc


def find_profile(db: Session, profile_id: int) -> Profile:
    profile = db.get(Profile, profile_id)
    if not profile:
        rows = db.execute(
            select(Profile.id, User.display_name)
            .join(User, User.id == Profile.user_id, isouter=True)
            .order_by(Profile.id)
        )
        known = ", ".join(f"{pid} ({name or 'unclaimed'})" for pid, name in rows) or "(none)"
        raise CSVImportError(f"No profile with id {profile_id}. Profiles: {known}")
    return profile


def find_status(db: Session, profile: Profile, name: str) -> BoardColumn:
    columns = list(
        db.scalars(select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position))
    )
    for column in columns:
        if column.name.casefold() == name.strip().casefold():
            return column
    raise CSVImportError(
        f"Profile {profile.id} has no status named {name!r}. Statuses: {', '.join(c.name for c in columns)}"
    )


def _unescape_status(name: str) -> str:
    """Undo the export's formula guard: "'=x" was written for "=x" so spreadsheets do not evaluate it."""
    return name[1:] if name[:1] == "'" and name[1:2] in ("=", "+", "-", "@") else name


def row_columns(db: Session, profile: Profile, rows: list[dict[str, str]]) -> list[BoardColumn | None]:
    """The status of every row from its `status` column. Raises, listing them all, if any is unknown or empty."""
    columns = {
        c.name.casefold(): c
        for c in db.scalars(
            select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position)
        )
    }
    if rows and "status" not in rows[0]:
        raise CSVImportError("The CSV has no status column; pass --status to choose where the games go")
    resolved: list[BoardColumn | None] = []
    bad: list[str] = []
    for row in rows:
        if not (row.get("igdb_id") or "").strip():
            resolved.append(None)  # skipped later, whatever its status
            continue
        name = (row.get("status") or "").strip()
        column = columns.get(name.casefold()) or columns.get(_unescape_status(name).casefold())
        if column is None:
            bad.append(repr(name) if name else "(empty)")
        resolved.append(column)
    if bad:
        raise CSVImportError(
            f"Profile {profile.id} has no status named {', '.join(dict.fromkeys(bad))}. "
            f"Statuses: {', '.join(c.name for c in columns.values())}. Pass --status to use one for every row"
        )
    return resolved


def import_rows(
    db: Session, profile: Profile, column: BoardColumn | None, rows: list[dict[str, str]], dry_run: bool = False
) -> Summary:
    """Add rows to `column`, or to each row's own `status` column when `column` is None."""
    summary = Summary()
    row_targets = [column] * len(rows) if column else row_columns(db, profile, rows)
    seen: set[int] = set()
    for row, target in zip(rows, row_targets, strict=True):
        title = (row.get("title") or "").strip() or "(untitled)"
        raw_id = (row.get("igdb_id") or "").strip()
        if not raw_id:
            summary.skipped.append(f"{title}: no IGDB id")
            continue
        try:
            igdb_id = int(raw_id)
        except ValueError:
            summary.failed.append(f"{title}: invalid IGDB id {raw_id!r}")
            continue
        label = f"{title} ({igdb_id})"
        in_library = igdb_id in seen or db.scalar(
            select(BoardCard.id).where(BoardCard.profile_id == profile.id, BoardCard.igdb_id == igdb_id)
        )
        if in_library:
            summary.existing.append(label)
            continue
        if dry_run:
            seen.add(igdb_id)
            summary.added.append(label)
            continue
        try:
            game = add_game_by_id(db, profile.id, igdb_id)
            if is_dlc(game):
                summary.skipped.append(f"{label}: DLC, which has no card of its own")
                continue
            card = ensure_card(db, profile.id, game, target.id, explicit=True)
            if card is not None and (row.get("hidden") or "").strip().casefold() in ("true", "1", "yes"):
                card.hidden = True  # as written by the export
            db.commit()
            seen.add(igdb_id)  # only after it worked, so a duplicate row can still retry a failed one
        except IGDBError as exc:
            db.rollback()
            summary.failed.append(f"{label}: {exc}")
            continue
        except Exception as exc:  # one bad row must not stop the rest
            db.rollback()
            summary.failed.append(f"{label}: unexpected {type(exc).__name__}: {exc}")
            continue
        summary.added.append(label)
    return summary


def _report(summary: Summary, column: BoardColumn | None, dry_run: bool) -> None:
    where = f" to {column.name}" if column else ""
    sections = [
        (f"{'Would add' if dry_run else 'Added'}{where}", summary.added),
        ("Already in library (left where they are)", summary.existing),
        ("Skipped", summary.skipped),
        ("Failed", summary.failed),
    ]
    for title, items in sections:
        if items:
            print(f"\n{title}:")
            for item in items:
                print(f"  - {item}")
    print(
        f"\n{'Dry run: ' if dry_run else ''}{len(summary.added)} {'to add' if dry_run else 'added'}, "
        f"{len(summary.existing)} already in library, {len(summary.skipped)} skipped, {len(summary.failed)} failed"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import games from a CSV with an igdb_id column into a profile.")
    parser.add_argument("path", type=Path, help="CSV file; needs an igdb_id column (title is used in messages)")
    parser.add_argument("--profile", type=int, required=True, help="profile id (the account's library)")
    parser.add_argument(
        "--status", help="status (board column) to add every game to; default: each row's own `status` column"
    )
    parser.add_argument("--dry-run", action="store_true", help="report what would happen without writing")
    args = parser.parse_args(argv)

    try:
        rows = read_rows(args.path)
        with SessionLocal() as db:
            profile = find_profile(db, args.profile)
            column = find_status(db, profile, args.status) if args.status else None
            summary = import_rows(db, profile, column, rows, args.dry_run)
    except CSVImportError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except OperationalError as exc:
        print(f"Error: the database is not ready ({exc.orig}). Run migrations first (`just migrate`).", file=sys.stderr)
        return 2
    _report(summary, column, args.dry_run)
    return 1 if summary.failed else 0


if __name__ == "__main__":
    sys.exit(main())
