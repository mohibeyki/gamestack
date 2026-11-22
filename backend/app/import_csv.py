"""One-off import of a CSV of games (with an igdb_id column) into a profile's library.

    cd backend && ../.venv/bin/python -m app.import_csv PATH --profile NAME --status STATUS [--dry-run]

Each row is added by IGDB ID the same way the app does it (metadata is fetched and cached from IGDB, so
the profile needs IGDB credentials). Games already in the profile's library are left where they are, and
rows without an igdb_id are skipped, so running it twice adds nothing the second time. --dry-run reports
what would happen without writing or contacting IGDB.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .board import ensure_card, is_dlc
from .database import SessionLocal
from .igdb import IGDBError, add_game_by_id
from .models import BoardCard, BoardColumn, Profile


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


def find_profile(db: Session, name: str) -> Profile:
    profile = db.scalar(select(Profile).where(Profile.name_key == " ".join(name.split()).casefold()))
    if not profile:
        names = ", ".join(db.scalars(select(Profile.name).order_by(Profile.name))) or "(none)"
        raise CSVImportError(f"No profile named {name!r}. Profiles: {names}")
    return profile


def find_status(db: Session, profile: Profile, name: str) -> BoardColumn:
    columns = list(
        db.scalars(select(BoardColumn).where(BoardColumn.profile_id == profile.id).order_by(BoardColumn.position))
    )
    for column in columns:
        if column.name.casefold() == name.strip().casefold():
            return column
    raise CSVImportError(
        f"Profile {profile.name!r} has no status named {name!r}. Statuses: {', '.join(c.name for c in columns)}"
    )


def import_rows(
    db: Session, profile: Profile, column: BoardColumn, rows: list[dict[str, str]], dry_run: bool = False
) -> Summary:
    summary = Summary()
    seen: set[int] = set()
    for row in rows:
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
        seen.add(igdb_id)
        if dry_run:
            summary.added.append(label)
            continue
        try:
            game = add_game_by_id(db, profile.id, igdb_id)
            if is_dlc(game):
                summary.skipped.append(f"{label}: DLC, which has no card of its own")
                continue
            ensure_card(db, profile.id, game, column.id)
            db.commit()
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


def _report(summary: Summary, column: BoardColumn, dry_run: bool) -> None:
    sections = [
        (f"{'Would add' if dry_run else 'Added'} to {column.name}", summary.added),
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
    parser.add_argument("--profile", required=True, help="profile name")
    parser.add_argument("--status", required=True, help="status (board column) to add the games to")
    parser.add_argument("--dry-run", action="store_true", help="report what would happen without writing")
    args = parser.parse_args(argv)

    try:
        rows = read_rows(args.path)
        with SessionLocal() as db:
            profile = find_profile(db, args.profile)
            column = find_status(db, profile, args.status)
            summary = import_rows(db, profile, column, rows, args.dry_run)
    except CSVImportError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    _report(summary, column, args.dry_run)
    return 1 if summary.failed else 0


if __name__ == "__main__":
    sys.exit(main())
