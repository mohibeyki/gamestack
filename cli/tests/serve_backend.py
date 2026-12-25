import os
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
port = int(sys.argv[1])

from app.config import get_settings  # noqa: E402

from tests import conftest  # noqa: E402

os.environ.update(
    {
        "GAMESTACK_AUTH": "accounts",
        "GAMESTACK_PUBLIC_ORIGIN": f"http://127.0.0.1:{port}",
        "DISCORD_CLIENT_ID": "",
        "DISCORD_CLIENT_SECRET": "",
        "LOG_LEVEL": "WARNING",
    }
)
get_settings.cache_clear()

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from app import auth, igdb, library, main  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import IGDBGame, User  # noqa: E402
from sqlalchemy import text  # noqa: E402
from tests.test_mcp import record, seed_games  # noqa: E402


def offline(*_args, **_kwargs):
    raise httpx.ConnectError("network is disabled in tests")


def search(db, query):
    game = db.merge(IGDBGame(igdb_id=50, name="Outer Wilds", raw_data=record(50, "Outer Wilds")))
    db.flush()
    return [{"id": game.igdb_id, "name": game.name, "aggregated_rating": 85.0}]


def fetched(db, igdb_id):
    return db.merge(IGDBGame(igdb_id=igdb_id, name="Outer Wilds", raw_data=record(igdb_id, "Outer Wilds")))


def seed() -> str:
    with SessionLocal() as db:
        sessions = {}
        for name, games in (
            (
                "Alex",
                [
                    (11, "Hades", "Owned", {"seconds": 80000, "minutes": 120, "critic": 93.4, "genre": "Roguelike"}),
                    (12, "Hades II", "Wishlist", {"seconds": 110000}),
                    (13, "Celeste", "Playing", {"seconds": 30000, "user_rating": 5, "notes": "Chapter 7 next."}),
                    (14, "Tunic", "Owned", {"seconds": 43000}),
                ],
            ),
            ("Sam", [(11, "Hades", "Playing", {})]),
        ):
            user = User(display_name=name)
            db.add(user)
            db.commit()
            sessions[name] = auth.create_session(db, user)
            seed_games(db, auth.current_profile(db, user).id, games)
        coming = db.get(IGDBGame, 12)
        release = datetime.now(timezone.utc) + timedelta(days=30)
        coming.release_date = release.date()
        coming.raw_data = record(12, "Hades II") | {
            "platforms": [6],
            "release_dates": [{"platform": 6, "date": int(release.timestamp())}],
        }
        db.commit()
    return sessions["Alex"]


httpx.get = httpx.post = offline
igdb.is_configured = lambda: True
igdb.upcoming_candidates = lambda *_args, **_kwargs: []
library.search_games = search
library.add_game_by_id = fetched

conftest._create_schema()
try:
    Base.metadata.create_all(engine)
    session = seed()
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run)
    thread.start()
    print(session, flush=True)
    sys.stdin.read()
    server.should_exit = True
    thread.join()
finally:
    engine.dispose()
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA {conftest.POSTGRES_SCHEMA} CASCADE"))
    engine.dispose()
