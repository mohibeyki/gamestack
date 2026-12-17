#!/usr/bin/env python3
"""A throwaway, seeded Gamestack backend for the iOS UI tests.

    DATABASE_URL=postgresql+psycopg://user@127.0.0.1:5432/uitest .venv/bin/python ios/Tools/uitest_backend.py [--dir DIR] [--port 8765]

Needs an empty PostgreSQL database (DATABASE_URL, or --database-url): the backend runs on PostgreSQL only. Every table is
emptied first, so use a throwaway database. Covers go to DIR (default: a fresh temp directory, never the repo's data/). It makes a fresh
encryption key, applies the migrations, seeds the one library (sign-in is off, `GAMESTACK_AUTH=none`, unless `--accounts`) with ~30 games across the statuses (covers, store
rows with playtime, achievements (a 100% Steam game and a PSN platinum), yearly goals, time to beat, playtime snapshots over ~5 months, card targets, a gone-cold game, a played-out unfinished game (Control: 25 h played of a 15 h main story), release dates that are upcoming or just
passed, finish dates in two years, a Steam connection with a wishlist result) then serves the API and the
cover images on 127.0.0.1:PORT until interrupted. Nothing is read from .env and nothing touches the network.

The UI tests (ios/GamestackUITests) skip themselves when http://127.0.0.1:8765 does not answer. Restart this script to
get a pristine database again. `--seed-only` seeds and exits.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import os
import struct
import sys
import tempfile
import zlib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# (igdb_id, title, status, steam minutes | None, steam achievements (earned, total) | None, PlayStation (minutes, trophy %,
# platinum) | None, rating, time to beat hours (hastily, normally, completely) | None)
GAMES = [
    (1001, "Hades", "Playlist", 5400, (38, 49), None, 5, (14, 22, 45)),
    (1002, "Celeste", "Completed", 2100, (32, 32), None, 5, (6, 8, 17)),
    (1003, "Disco Elysium: The Final Cut", "Finished", 3300, (20, 54), None, 4, (15, 21, 33)),
    (1004, "Hollow Knight", "Playlist", 4200, (30, 63), None, 5, (20, 26, 42)),
    (1005, "Stardew Valley", "Owned", 9000, (15, 49), None, None, (30, 53, 120)),
    (1006, "The Witcher 3: Wild Hunt - Game of the Year Edition", "Finished", 12000, (40, 78), None, 5, (45, 52, 172)),
    (1007, "Elden Ring", "Playlist", None, None, (7200, 62, False), 4, (40, 60, 135)),
    (1008, "Bloodborne", "Completed", None, None, (4800, 100, True), 5, (25, 34, 80)),
    (1009, "Portal 2", "Finished", 900, (51, 51), None, 5, (6, 8, 22)),
    (1010, "Hi-Fi Rush", "Owned", 0, (0, 50), None, None, (9, 13, 20)),
    (1011, "Cyberpunk 2077", "Owned", 600, (4, 44), None, None, (25, 26, 106)),
    (1012, "Baldur's Gate 3", "Playlist", 21000, (28, 54), None, 5, (50, 75, 180)),
    (1013, "Outer Wilds", "Wishlist", None, None, None, None, (13, 17, 25)),
    (1014, "Hades II", "Wishlist", None, None, None, None, None),
    (1015, "Tunic", "Wishlist", None, None, None, None, (8, 12, 17)),
    (1016, "Sekiro: Shadows Die Twice", "Gave up", 540, (6, 34), None, 3, (23, 30, 60)),
    (1017, "Death Stranding", "Gave up", 1300, (10, 66), None, 2, (28, 38, 62)),
    (1018, "A Plague Tale: Innocence", "Finished", None, None, (1100, 70, False), 4, (9, 11, 15)),
    (1019, "God of War Ragnarok", "Owned", None, None, (0, None, False), None, (24, 33, 60)),
    (1020, "Return of the Obra Dinn", "Completed", 1020, (14, 14), None, 5, (7, 10, 15)),
    (1021, "Slay the Spire", "Owned", 7800, (20, 40), None, 4, None),
    (1022, "Control: Ultimate Edition", "Owned", 1500, None, None, None, (11, 15, 24)),
    (1023, "Nier: Automata", "Playlist", 2400, (12, 38), None, 4, (22, 26, 57)),
    (1024, "Dead Cells", "Owned", 3000, (24, 48), None, 4, (15, 22, 60)),
    (1025, "Spelunky 2", "Not gonna bother", None, None, None, None, None),
    (1026, "Inscryption", "Owned", 780, (8, 31), None, None, (10, 15, 20)),
    (1027, "Persona 5 Royal", "Playlist", None, None, (9000, 35, False), None, (80, 102, 145)),
    (1028, "Neon White", "Wishlist", None, None, None, None, (4, 5, 15)),
    (1029, "Pentiment", "Finished", 1200, (25, 36), None, 4, (14, 16, 24)),
    (1030, "Ghost of Tsushima Director's Cut", "Owned", None, None, (0, 5, False), None, (22, 29, 51)),
    (1031, "Untitled Goose Game", "Owned", 300, None, None, None, (3, 4, 6)),
]
# IGDB game modes (1 single player, 2 multiplayer, 3 co-op) of the games Play together shows as multiplayer.
GAME_MODES = {1001: [1], 1002: [1], 1005: [1, 2, 3], 1012: [1, 2, 3], 1013: [1]}
# The friend Sam (a second user on the server) for Play together: igdb_id -> status, with a Steam row for the owned ones.
FRIEND_NAME = "Sam"
FRIEND_GAMES = {1001: "Owned", 1005: "Owned", 1012: "Owned", 1013: "Wishlist", 1002: "Completed"}
# Hidden cards: kept in their status but left out of the columns, so the Library has a Hidden entry.
HIDDEN = {1031}
# Xbox rows (title id, minutes, achievements earned, total) on games that also have another store.
XBOX = {1024: ("1915333333", 600, 10, 30)}
# igdb_id -> (days from today, IGDB date_format) for games that release soon or just did, plus "Q2 2027" and "2027"
# entries; shown on the Upcoming screen. date_format: 0 day, 1 month, 2 year, 3-6 Q1-Q4.
RELEASES = {1014: (9, 0), 1015: (-6, 0), 1028: (45, 1), 1013: (None, 4), 1019: (None, 2)}
# IGDB platform ids the Upcoming stub uses.
PC, PS5, SWITCH = 6, 167, 130
# What the stubbed IGDB answers for Upcoming: (igdb_id, title, days from today (None: no date), date_format, platform ids).
# 1014 and 1015 are library games; 7001-7004 are not. The library games with a date ahead that the stub does not list
# (1013, 1019, 1028: a quarter, a year, a month) still show, as the real Upcoming merges them in from the library.
# 7002 is dated next year, so it is "Next year and later" on any day; 7004 is a Switch game and only shows once Switch is chosen (the seeded stores are Steam, PlayStation, GOG, Xbox).
UPCOMING_STUB = [
    (1015, "Tunic", -6, 0, (PC, PS5)),
    (1014, "Hades II", 9, 0, (PC, PS5)),
    (7001, "Starfall Odyssey", 40, 0, (PC, PS5)),
    (7002, "Hollow Tides", "next-year", 2, (PS5,)),
    (7003, "Project Ember", None, 0, (PC,)),
    (7004, "Switch Only Quest", 60, 0, (SWITCH,)),
]
# Steam titles IGDB could not match: they show under "Unmatched titles" on the Sync screen (app id -> title).
UNMATCHED_STEAM = {"990001": "Mystery Steam Game", "990002": "Another Mystery Game", "990003": "Third Mystery Game"}
# Known to the database but not in the library: the game detail offers "Add to library".
NOT_IN_LIBRARY = [(9001, "Sifu"), (9002, "Journey")]
# Card targets: Hollow Knight is a "beat" still in progress, Celeste (all 32 achievements) is a "complete" already met,
# Baldur's Gate 3 is "endless" (it has its own section on Home).
TARGETS = {1004: "beat", 1002: "complete", 1012: "endless"}
# Gone cold: unfinished with playtime, last played this many days ago (store date and playtime snapshots both).
COLD_DAYS = {1016: 90}
GOG_ITEMS = {1002: "1207666353", 1021: "1207665603"}

STEAM_ACHIEVEMENTS = {  # igdb_id -> [(api name, name, description, hidden, rarity)]
    1001: [
        ("ACH_ESCAPE", "Escaped!", "Escape from the Underworld.", False, 82.4),
        ("ACH_WEAPON", "Arsenal", "Unlock every weapon aspect.", False, 12.1),
        ("ACH_HEART", "Heart of the House", "Befriend every resident.", False, 7.3),
        ("ACH_SECRET", "The Real Ending", "Reach the true ending.", True, 3.2),
        ("ACH_FISH", "Gone Fishing", "Catch a fish.", False, 41.0),
    ],
    1004: [
        ("H_MANTIS", "Mantis Lords", "Defeat the Mantis Lords.", False, 25.5),
        ("H_RADIANCE", "Radiant", "Defeat the Radiance.", True, 2.1),
        ("H_CHARM", "Charmed", "Equip a charm.", False, 90.0),
    ],
    1002: [
        ("C_SUMMIT", "Summit", "Reach the summit.", False, 76.0),
        ("C_BERRY", "Strawberries", "Collect every strawberry.", False, 5.4),
    ],
    # A second 100% Steam game (Celeste is the first): every achievement earned.
    1020: [
        ("O_FIRST", "Memento Mortem", "Solve your first fate.", False, 61.0),
        ("O_ALL", "Every Soul", "Name every soul on board.", False, 8.5),
        ("O_END", "Final Word", "Reach the end.", False, 0.8),
    ],
}
# The trophy list's DLC pack (group id "001"): its trophies show under their own heading.
PSN_DLC_TROPHIES = {"5", "6"}
PSN_TROPHIES = [  # (id, name, description, type, rarity, earned)
    ("1", "Platinum Trophy", "Earn every trophy.", "platinum", 4.2, True),
    ("2", "Hunter of Dreams", "Defeat the Cleric Beast.", "gold", 40.2, True),
    ("3", "Moonlit Hunt", "Defeat Vicar Amelia.", "silver", 28.0, True),
    ("4", "First Steps", "Leave the clinic.", "bronze", 95.1, True),
    ("5", "Old Hunters", "Complete the DLC.", "gold", 11.0, False),
    ("6", "Hunter's Nightmare", "Explore the nightmare.", "silver", 14.0, True),
]


def png(width: int, height: int, hue: float) -> bytes:
    """A small gradient PNG, no imaging library needed."""
    rows = bytearray()
    for y in range(height):
        shade = 0.35 + 0.45 * (1 - y / height)
        r, g, b = (int(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.55, shade))
        rows += b"\x00" + bytes((r, g, b)) * width
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


ACCOUNT_NAME = "Ada Tester"


def seed_catalog(db, base: str, now: datetime) -> None:
    """The IGDB games every library shares (added once)."""
    from app.achievements import replace_trophy_groups
    from app.models import GameRelationship, IGDBGame

    def release_for(igdb_id: int) -> tuple[date, list[dict]]:
        """(release_date, IGDB release_dates entries) of a game: the upcoming ones follow RELEASES."""
        if igdb_id not in RELEASES:
            return date(2015 + igdb_id % 9, 1 + igdb_id % 12, 1 + igdb_id % 27), []
        days, fmt = RELEASES[igdb_id]
        when = date(2027, 6, 30) if fmt == 4 else date(2027, 12, 31) if fmt == 2 else now.date() + timedelta(days=days)
        stamp = int(datetime(when.year, when.month, when.day, tzinfo=timezone.utc).timestamp())
        return when, [{"date": stamp, "date_format": fmt, "platform": {"id": PC, "abbreviation": "PC"}}]

    def make_game(igdb_id: int, title: str, ttb=None, **extra) -> None:
        hue = (igdb_id * 0.137) % 1
        released, release_dates = release_for(igdb_id)
        game = IGDBGame(
            igdb_id=igdb_id, name=title, slug=title.lower().replace(" ", "-"),
            cover_url=f"{base}/covers/{igdb_id}.png",
            aggregated_rating=70 + (igdb_id % 25), release_date=released,
            raw_data={
                "id": igdb_id, "name": title,
                "summary": f"{title} is a made-up game used by the UI tests. " + "It has a summary long enough to wrap over a few lines on a phone. " * 2,
                "genres": [{"name": "Adventure"}, {"name": "Role-playing (RPG)"}],
                "platforms": [{"id": PC, "name": "PC (Microsoft Windows)"}, {"id": PS5, "name": "PlayStation 5"}],
                "involved_companies": [{"developer": True, "company": {"name": "Seed Studio"}}],
                "hue": hue,
                "release_dates": release_dates,
                **({"game_modes": GAME_MODES[igdb_id]} if igdb_id in GAME_MODES else {}),
                **extra,
            },
        )
        if ttb:
            game.ttb_hastily, game.ttb_normally, game.ttb_completely = (int(h * 3600) for h in ttb)
            game.ttb_count = 120
        game.ttb_checked_at = now
        db.add(game)

    for game in GAMES:
        make_game(game[0], game[1], game[7])
    for igdb_id, title in NOT_IN_LIBRARY:
        make_game(igdb_id, title, (6, 9, 14))
    make_game(9100, "Hades: Cosmetic Pack", None, game_type=1)
    db.flush()
    db.add(GameRelationship(parent_igdb_id=1001, child_igdb_id=9100, kind="dlc"))
    replace_trophy_groups(db, "NPWR01008_00", [{"group_id": "default", "name": "Bloodborne"}, {"group_id": "001", "name": "The Old Hunters"}])


def seed_library(db, profile, base: str, now: datetime) -> None:
    """One library on the shared catalog: the board, store rows, achievements, goals."""
    from sqlalchemy import select

    from app.achievements import replace_achievements
    from app.models import (
        BoardCard, BoardColumn, GOGLibraryItem, IntegrationCredential, PlaytimeSnapshot, PSNLibraryItem, SteamLibraryItem,
        SyncRun, XboxLibraryItem,
    )
    from app.security import encrypt_secret

    ada = profile
    # Yearly goals for the Progress screen: well ahead on finished games, a platinum goal to set the sheet against.
    ada.goal_finished_per_year, ada.goal_platinums_per_year = 8, 3
    columns = {c.name: c for c in db.scalars(select(BoardColumn).where(BoardColumn.profile_id == ada.id))}

    positions: dict[str, int] = {}
    for igdb_id, title, status, steam, ach, psn, rating, ttb in GAMES:
        column = columns[status]
        positions[status] = positions.get(status, 0) + 1024
        db.add(BoardCard(
            profile_id=ada.id, igdb_id=igdb_id, column_id=column.id, position=positions[status], user_rating=rating,
            finish_date=date(2026 if igdb_id % 3 == 0 else 2025, 1 + igdb_id % 10, 3 + igdb_id % 20) if status in ("Finished", "Completed") else None,
            notes="Loved the second act." if igdb_id == 1004 else "", target=TARGETS.get(igdb_id), hidden=igdb_id in HIDDEN,
        ))
        if steam is not None or ach is not None:
            app_id = str(igdb_id * 10)
            db.add(SteamLibraryItem(
                profile_id=ada.id, app_id=app_id, source_title=title, igdb_id=igdb_id, match_method="steam_app_id",
                playtime_forever=steam, last_played_at=now - timedelta(days=COLD_DAYS.get(igdb_id, igdb_id % 40)) if steam else None,
                achievements_earned=ach[0] if ach else None, achievements_total=ach[1] if ach else None,
                last_achievement_at=now - timedelta(days=3) if ach and ach[0] else None, achievements_playtime=steam,
            ))
            if steam:
                # Snapshots over five months (the first is a baseline, not activity) so the activity chart,
                # the per-game history and the year in review have something to show.
                for offset, minutes in ((160, max(steam - 1800, 0)), (95, max(steam - 1200, 0)), (40, max(steam - 600, 0)),
                                        (12, max(steam - 240, 0)), (1, steam)):
                    db.add(PlaytimeSnapshot(profile_id=ada.id, store="steam", item_key=app_id, igdb_id=igdb_id,
                                            captured_at=now - timedelta(days=offset + COLD_DAYS.get(igdb_id, 1) - 1), playtime_minutes=minutes))
        if psn is not None:
            minutes, trophy, platinum = psn
            title_id = f"PPSA{igdb_id:05d}_00"
            db.add(PSNLibraryItem(
                profile_id=ada.id, title_id=title_id, source_title=title, platforms="PS5", igdb_id=igdb_id,
                match_method="title", playtime_forever=minutes, play_count=3, last_played_at=now - timedelta(days=9) if minutes else None,
                sources="purchased,played", ps_plus=igdb_id == 1018, trophy_progress=trophy, platinum=platinum,
                last_trophy_at=now - timedelta(days=5) if trophy else None, raw_data={"owned": True},
            ))
            if minutes:
                for offset, value in ((30, max(minutes - 500, 0)), (2, minutes)):
                    db.add(PlaytimeSnapshot(profile_id=ada.id, store="psn", item_key=title_id, igdb_id=igdb_id,
                                            captured_at=now - timedelta(days=offset), playtime_minutes=value))
        if igdb_id in XBOX:
            title_id, minutes, earned, total = XBOX[igdb_id]
            db.add(XboxLibraryItem(
                profile_id=ada.id, title_id=title_id, source_title=title, igdb_id=igdb_id, match_method="title",
                playtime_forever=minutes, last_played_at=now - timedelta(days=20), achievements_earned=earned,
                achievements_total=total, last_achievement_at=now - timedelta(days=20),
            ))
        if igdb_id in GOG_ITEMS:
            db.add(GOGLibraryItem(profile_id=ada.id, product_id=GOG_ITEMS[igdb_id], source_title=title, igdb_id=igdb_id, match_method="title"))

    for igdb_id, rows in STEAM_ACHIEVEMENTS.items():
        earned_n = {1001: 3, 1004: 2, 1002: 2, 1020: 3}[igdb_id]
        replace_achievements(db, ada.id, "steam", str(igdb_id * 10), str(igdb_id * 10), [
            {"achievement_id": api, "name": name, "description": desc, "hidden": hidden, "rarity": rarity,
             "earned": i < earned_n, "earned_at": now - timedelta(days=4 + i * 20),
             "icon_url": f"{base}/covers/{igdb_id}.png", "icon_locked_url": f"{base}/covers/{igdb_id}.png"}
            for i, (api, name, desc, hidden, rarity) in enumerate(rows)
        ])
    replace_achievements(db, ada.id, "psn", "PPSA01008_00", "NPWR01008_00", [
        {"achievement_id": tid, "name": name, "description": desc, "trophy_type": kind, "rarity": rarity, "group_id": "001" if tid in PSN_DLC_TROPHIES else "default",
         "earned": earned, "earned_at": now - timedelta(days=10 + int(tid)), "icon_url": f"{base}/covers/1008.png"}
        for tid, name, desc, kind, rarity, earned in PSN_TROPHIES
    ])
    replace_achievements(db, ada.id, "xbox", XBOX[1024][0], XBOX[1024][0], [
        {"achievement_id": f"X{i}", "name": f"Xbox achievement {i}", "description": "Made up for the UI tests.", "rarity": 20.0 + i,
         "earned": i <= 2, "earned_at": now - timedelta(days=20), "icon_url": f"{base}/covers/1024.png"}
        for i in range(1, 4)
    ])
    for app_id, title in UNMATCHED_STEAM.items():
        db.add(SteamLibraryItem(profile_id=ada.id, app_id=app_id, source_title=title, playtime_forever=120))
    # A connected Steam account (the server key is fake and Steam's URL points nowhere: nothing here calls Steam), so the Sync screen has the wishlist switch.
    db.add(IntegrationCredential(profile_id=ada.id, platform="steam", encrypted_payload=encrypt_secret(
        json.dumps({"steam_id": "76561198000000000"}))))
    db.add(SyncRun(profile_id=ada.id, platform="steam", status="completed", started_at=now - timedelta(hours=5),
                   finished_at=now - timedelta(hours=5) + timedelta(seconds=40),
                   summary={"matched": 18, "unmatched": 2, "wishlist_items": 12, "wishlist_matched": 10, "wishlist_unmatched": 2,
                            "wishlist_in_library": 3, "wishlist_added": 7}))


def seed_friend(db) -> None:
    """A second user with a small library that overlaps the main one, for Play together."""
    from sqlalchemy import select

    from app.board import create_profile
    from app.models import BoardCard, BoardColumn, SteamLibraryItem, User

    user = User(display_name=FRIEND_NAME)
    db.add(user)
    db.flush()
    friend = create_profile(db, user.id)
    db.flush()
    columns = {c.name: c for c in db.scalars(select(BoardColumn).where(BoardColumn.profile_id == friend.id))}
    for position, (igdb_id, status) in enumerate(FRIEND_GAMES.items(), 1):
        db.add(BoardCard(profile_id=friend.id, igdb_id=igdb_id, column_id=columns[status].id, position=position * 1024,
                         finish_date=date(2025, 5, 5) if status == "Completed" else None))
        if status != "Wishlist":
            db.add(SteamLibraryItem(profile_id=friend.id, app_id=str(igdb_id * 10), source_title=str(igdb_id), igdb_id=igdb_id,
                                    match_method="steam_app_id", playtime_forever=600))


def seed(base: str, accounts: bool = False) -> str | None:
    from app.board import create_profile
    from app.database import SessionLocal

    now = datetime.now(timezone.utc).replace(microsecond=0)
    with SessionLocal() as db:
        user = None
        if accounts:
            from app.models import DiscordAccount, User

            user = User(display_name=ACCOUNT_NAME)
            db.add(user)
            db.flush()
            db.add(DiscordAccount(user_id=user.id, discord_id="100000000000000001", username="ada#0001"))
        seed_catalog(db, base, now)
        profile = create_profile(db, user.id if user else None)
        db.flush()
        seed_library(db, profile, base, now)
        seed_friend(db)
        db.commit()
        if user is None:
            return None
        from app.auth import create_session

        return create_session(db, user)


def add_isolated_library_routes(app, base: str) -> None:
    """Each UI test works in a library of its own: POST /uitest/libraries seeds one and answers with a token; a request
    with `Authorization: Bearer <token>` (which `-debugSessionToken` makes the app send) gets that library instead of the first."""
    from fastapi import Depends, Header

    from app.auth import current_profile, delete_profile, require_user
    from app.board import create_profile
    from app.database import SessionLocal, get_db
    from app.models import Profile

    token_prefix = "uitest-library-"
    default_profile = app.dependency_overrides.get(current_profile, current_profile)

    def library_profile(authorization: str | None = Header(None), db=Depends(get_db), user=Depends(require_user)):
        if authorization and authorization.startswith(f"Bearer {token_prefix}"):
            profile = db.get(Profile, int(authorization.removeprefix(f"Bearer {token_prefix}")))
            if profile is not None:
                return profile
        return default_profile(db=db, user=user)

    app.dependency_overrides[current_profile] = library_profile

    @app.post("/uitest/libraries")
    def create_library() -> dict:
        with SessionLocal() as db:
            profile = create_profile(db, None)
            db.flush()
            seed_library(db, profile, base, datetime.now(timezone.utc).replace(microsecond=0))
            db.commit()
            return {"token": f"{token_prefix}{profile.id}"}

    @app.delete("/uitest/libraries/{token}", status_code=204)
    def delete_library(token: str) -> None:
        with SessionLocal() as db:
            profile = db.get(Profile, int(token.removeprefix(token_prefix)))
            if profile is not None:
                delete_profile(db, profile)
                db.commit()


def upcoming_stub(base: str) -> list[dict]:
    """The IGDB records Upcoming asks for, dated from today."""
    today = datetime.now(timezone.utc).date()
    records = []
    for igdb_id, title, days, fmt, platform_ids in UPCOMING_STUB:
        entries = []
        if days is not None:
            when = date(today.year + 1, 12, 31) if days == "next-year" else today + timedelta(days=days)
            stamp = int(datetime(when.year, when.month, when.day, tzinfo=timezone.utc).timestamp())
            entries = [{"date": stamp, "date_format": fmt, "platform": platform} for platform in platform_ids]
        records.append({
            "id": igdb_id, "name": title, "hypes": 100 - igdb_id % 100, "cover": {"id": igdb_id, "url": f"{base}/covers/{igdb_id}.png"},
            "platforms": [{"id": platform} for platform in platform_ids], "release_dates": entries,
        })
    return records


def reset_database() -> None:
    """Starts from an empty schema, so a restart gives a pristine library."""
    from sqlalchemy import text

    from app.database import engine

    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dir", help="where the database and covers go (default: a new temp directory)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"), help="a throwaway PostgreSQL database (default: $DATABASE_URL)")
    parser.add_argument("--accounts", action="store_true", help="GAMESTACK_AUTH=accounts: one user (Discord linked) owns the library; the session token is printed and written to --token-file")
    parser.add_argument("--token-file", help="where --accounts writes the session token (default: DIR/session-token)")
    parser.add_argument("--seed-only", action="store_true")
    args = parser.parse_args()

    work = Path(args.dir or tempfile.mkdtemp(prefix="gamestack-uitest-")).resolve()
    if work == REPO / "data" or REPO / "data" in work.parents:
        sys.exit("refusing to use the repository's data directory")
    work.mkdir(parents=True, exist_ok=True)
    if not args.database_url:
        sys.exit("set DATABASE_URL (or --database-url) to a throwaway PostgreSQL database")
    covers = work / "web" / "covers"
    covers.mkdir(parents=True, exist_ok=True)
    (work / "web" / "index.html").write_text("<!doctype html><title>Gamestack UI test backend</title>")
    ids = [g[0] for g in GAMES] + [g[0] for g in NOT_IN_LIBRARY] + [g[0] for g in UPCOMING_STUB]
    for igdb_id in ids:
        (covers / f"{igdb_id}.png").write_bytes(png(120, 160, (igdb_id * 0.137) % 1))

    from cryptography.fernet import Fernet

    # Everything the app reads is set here, before it is imported; .env is ignored by overriding what matters.
    os.environ.update({
        "DATABASE_URL": args.database_url, "FRONTEND_DIST": str(work / "web"),
        "APP_ENCRYPTION_KEY": Fernet.generate_key().decode(), "AUTO_SYNC_HOURS": "0",
        "GAMESTACK_AUTH": "accounts" if args.accounts else "none", "GAMESTACK_ALLOWED_HOSTS": "localhost,127.0.0.1,::1",
        "GAMESTACK_PUBLIC_ORIGIN": f"http://127.0.0.1:{args.port}" if args.accounts else "",
        "DISCORD_CLIENT_ID": "uitest" if args.accounts else "", "DISCORD_CLIENT_SECRET": "uitest" if args.accounts else "",
        "IGDB_CLIENT_ID": "", "IGDB_CLIENT_SECRET": "", "STEAM_API_KEY": "uitest-key", "STEAM_API_URL": "http://127.0.0.1:9", "ENABLE_DOCS": "false",
    })
    sys.path.insert(0, str(REPO / "backend"))
    os.chdir(REPO / "backend")
    from app import igdb
    from app.migrate import migrate

    # Only the Upcoming gate sees IGDB as set up (its answers are stubbed); everything else, like Sync, still sees no keys.
    igdb.is_configured = lambda: sys._getframe(2).f_code.co_name == "get_upcoming"
    igdb.upcoming_candidates = lambda db, since, until, platform_ids, refresh=False: upcoming_stub(f"http://127.0.0.1:{args.port}")

    reset_database()
    migrate()
    token = seed(f"http://127.0.0.1:{args.port}", accounts=args.accounts)
    print(f"seeded {args.database_url.rsplit('@', 1)[-1]}", flush=True)
    if token:
        token_file = Path(args.token_file) if args.token_file else work / "session-token"
        token_file.write_text(token)
        print(f"session token in {token_file}", flush=True)
    if args.seed_only:
        return
    import uvicorn

    from app.main import app

    add_isolated_library_routes(app, f"http://127.0.0.1:{args.port}")
    print(f"serving http://127.0.0.1:{args.port} (Ctrl-C to stop)", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
