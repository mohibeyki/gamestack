"""IGDB time to beat: fetching and caching, the backfill after syncs, the API fields and the backlog statistics."""

import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import igdb, main, runs
from app.database import Base, get_db
from app.integrations import save_credentials
from app.models import BoardCard, BoardColumn, IGDBGame, Profile, SyncRun, utcnow

BACKEND = Path(__file__).resolve().parents[1]
HOUR = 3600


@pytest.fixture
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def client(factory):
    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


class FakeIGDB:
    """Stands in for igdb._request: answers game_time_to_beats and games queries from canned data."""

    def __init__(self, monkeypatch):
        self.ttb: list[dict] = []
        self.games: dict[int, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail = False
        monkeypatch.setattr(igdb, "_request", self)

    def __call__(self, db, profile_id, query, endpoint="games"):
        self.calls.append((endpoint, query))
        if self.fail:
            raise igdb.IGDBError("IGDB returned HTTP 500")
        if endpoint == igdb.TTB_ENDPOINT:
            wanted = {int(x) for x in query.split("game_id = (")[1].split(")")[0].split(",")}
            return [r for r in self.ttb if r["game_id"] in wanted]
        if endpoint == "games":
            wanted = {int(x) for x in query.split("where id = (")[1].split(")")[0].split(",")}
            return [g for i, g in self.games.items() if i in wanted]
        return []

    def ttb_calls(self):
        return [q for e, q in self.calls if e == igdb.TTB_ENDPOINT]


@pytest.fixture
def fake(monkeypatch):
    return FakeIGDB(monkeypatch)


def profile_with_games(factory, specs, igdb_creds=True):
    """specs: (igdb_id, status name, ttb dict or None). Returns (profile id, request headers)."""
    with factory() as db:
        count = len(db.scalars(select(Profile)).all())
        profile = Profile(name=f"Me{count}", name_key=f"me{count}")
        db.add(profile)
        db.flush()
        columns: dict[str, BoardColumn] = {}
        for _, status, _ in specs:
            if status not in columns:
                columns[status] = BoardColumn(profile_id=profile.id, name=status, position=(len(columns) + 1) * 1024)
                db.add(columns[status])
        db.flush()
        for igdb_id, status, ttb in specs:
            fields = {}
            if ttb:
                fields = {f"ttb_{k}": int(v * HOUR) for k, v in ttb.items() if k != "count"} | {
                    "ttb_count": ttb.get("count"),
                    "ttb_checked_at": utcnow(),
                }
            db.add(IGDBGame(igdb_id=igdb_id, name=f"Game {igdb_id}", slug=f"g{igdb_id}", raw_data={}, **fields))
            db.flush()
            db.add(BoardCard(profile_id=profile.id, igdb_id=igdb_id, column_id=columns[status].id, position=1024))
        if igdb_creds:
            save_credentials(db, profile.id, "igdb", {"client_id": "id", "client_secret": "secret"})
        db.commit()
        return profile.id, {"X-Gamestack-Profile": str(profile.id)}


def game(factory, igdb_id):
    with factory() as db:
        return db.get(IGDBGame, igdb_id)


# ---------------------------------------------------------------------------------------------------
# fetching


def test_fetch_saves_seconds_and_remembers_games_without_a_figure(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", None), (2, "Owned", None)])
    fake.ttb = [{"game_id": 1, "hastily": 36000, "normally": 43200, "completely": 72000, "count": 14}]
    with factory() as db:
        assert igdb.fetch_time_to_beat(db, pid, [1, 2, 99]) == 1
    one, two = game(factory, 1), game(factory, 2)
    assert (one.ttb_hastily, one.ttb_normally, one.ttb_completely, one.ttb_count) == (36000, 43200, 72000, 14)
    assert two.ttb_normally is None and two.ttb_checked_at is not None
    assert "fields game_id,hastily,normally,completely,count;" in fake.ttb_calls()[0]


def test_fetch_batches_by_game_id_and_picks_the_best_supported_row(factory, fake):
    pid, _ = profile_with_games(factory, [(i, "Owned", None) for i in range(1, 251)])
    fake.ttb = [
        {"game_id": 5, "normally": 3600, "count": 1},
        {"game_id": 5, "normally": 7200, "count": 9},
        {"game_id": 6, "hastily": 0, "normally": None, "completely": 1800},  # zero and null are "unknown"
    ]
    with factory() as db:
        igdb.fetch_time_to_beat(db, pid, list(range(1, 251)))
    assert len(fake.ttb_calls()) == 2  # 200 + 50 ids, not one request per game
    assert game(factory, 5).ttb_normally == 7200
    six = game(factory, 6)
    assert (six.ttb_hastily, six.ttb_normally, six.ttb_completely) == (None, None, 1800)


def test_fetch_keeps_an_earlier_figure_when_igdb_stops_listing_it(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", {"normally": 10})])
    with factory() as db:
        igdb.fetch_time_to_beat(db, pid, [1])
    assert game(factory, 1).ttb_normally == 10 * HOUR


def test_igdb_failure_marks_nothing_and_helpers_swallow_it(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", None)])
    fake.fail = True
    with factory() as db, pytest.raises(igdb.IGDBError):
        igdb.fetch_time_to_beat(db, pid, [1])
    with factory() as db:
        igdb.refresh_time_to_beat(db, pid, [1])  # no exception
    assert game(factory, 1).ttb_checked_at is None


def test_adding_a_game_fetches_its_time_to_beat(factory, fake):
    pid, _ = profile_with_games(factory, [])
    fake.games = {7: {"id": 7, "name": "New game"}}
    fake.ttb = [{"game_id": 7, "normally": 18000, "count": 3}]
    with factory() as db:
        added = igdb.add_game_by_id(db, pid, 7)
    assert added.ttb_normally == 18000
    # a failing time-to-beat lookup does not fail adding the game
    fake.games[8] = {"id": 8, "name": "Other"}
    real = fake.__call__

    def flaky(db, profile_id, query, endpoint="games"):
        if endpoint == igdb.TTB_ENDPOINT:
            raise igdb.IGDBError("down")
        return real(db, profile_id, query, endpoint)

    igdb._request = flaky
    with factory() as db:
        assert igdb.add_game_by_id(db, pid, 8).name == "Other"


# ---------------------------------------------------------------------------------------------------
# backfill


def test_backfill_is_bounded_and_asks_never_checked_games_first(factory, fake):
    pid, _ = profile_with_games(factory, [(i, "Owned", None) for i in range(1, 6)] + [(6, "Owned", {"normally": 2})])
    with factory() as db:
        igdb.backfill_time_to_beat(db, pid, limit=3)
    assert len(fake.ttb_calls()) == 1
    asked = {int(x) for x in fake.ttb_calls()[0].split("game_id = (")[1].split(")")[0].split(",")}
    assert asked == {1, 2, 3}
    with factory() as db:
        igdb.backfill_time_to_beat(db, pid, limit=3)
    asked = {int(x) for x in fake.ttb_calls()[1].split("game_id = (")[1].split(")")[0].split(",")}
    assert asked == {4, 5}  # 1-3 were just checked and 6 has a recent figure


def test_unknown_games_are_asked_again_only_after_a_month(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", None), (2, "Owned", {"normally": 2})])
    with factory() as db:
        igdb.backfill_time_to_beat(db, pid)
        assert igdb.backfill_time_to_beat(db, pid) == 0
        assert len(fake.ttb_calls()) == 1
        one, two = db.get(IGDBGame, 1), db.get(IGDBGame, 2)
        one.ttb_checked_at = two.ttb_checked_at = utcnow() - igdb.TTB_RECHECK_UNKNOWN - timedelta(days=1)
        db.commit()
        assert igdb.backfill_time_to_beat(db, pid) == 0  # the unknown game is asked again, the known one is not
        assert len(fake.ttb_calls()) == 2 and "game_id = (1);" in fake.ttb_calls()[1]
        two.ttb_checked_at = utcnow() - igdb.TTB_RECHECK_KNOWN - timedelta(days=1)
        db.commit()
        igdb.backfill_time_to_beat(db, pid)
        assert "game_id = (2);" in fake.ttb_calls()[2]


def test_only_the_profiles_own_games_are_backfilled(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", None)])
    with factory() as db:
        db.add(IGDBGame(igdb_id=50, name="Catalog only", raw_data={}))
        db.commit()
        igdb.backfill_time_to_beat(db, pid)
    assert "game_id = (1);" in fake.ttb_calls()[0]


# ---------------------------------------------------------------------------------------------------
# API


def test_board_and_game_detail_expose_hours_and_null_when_unknown(client, factory):
    pid, h = profile_with_games(
        factory,
        [(1, "Owned", {"hastily": 8.46, "normally": 12, "completely": 20.3, "count": 14}), (2, "Owned", None)],
        igdb_creds=False,
    )
    cards = {c["igdb_id"]: c for col in client.get("/api/v1/board", headers=h).json()["columns"] for c in col["cards"]}
    assert cards[1]["game"]["time_to_beat"] == {"hastily": 8.5, "normally": 12.0, "completely": 20.3, "count": 14}
    assert cards[2]["game"]["time_to_beat"] is None
    assert client.get("/api/v1/games/1", headers=h).json()["game"]["time_to_beat"]["normally"] == 12.0
    assert client.get("/api/v1/games/2", headers=h).json()["game"]["time_to_beat"] is None


def test_partial_figures_keep_missing_fields_null(client, factory):
    _, h = profile_with_games(factory, [(1, "Owned", {"completely": 30})], igdb_creds=False)
    ttb = client.get("/api/v1/games/1", headers=h).json()["game"]["time_to_beat"]
    assert ttb == {"hastily": None, "normally": None, "completely": 30.0, "count": None}


def test_loading_the_board_never_calls_igdb(client, factory, fake):
    _, h = profile_with_games(factory, [(1, "Owned", None)])
    assert client.get("/api/v1/board", headers=h).status_code == 200
    assert fake.calls == []  # the request path reads only the local database


def test_a_sync_backfills_the_profiles_due_games_at_its_end(factory, fake, monkeypatch):
    pid, _ = profile_with_games(factory, [(1, "Owned", None), (2, "Owned", {"normally": 2})])
    fake.ttb = [{"game_id": 1, "normally": 7200}]
    with factory() as db:
        run = SyncRun(profile_id=pid, platform="gog", status="queued", summary={})
        db.add(run)
        db.commit()
        runs.run_job(db, run.id, (), {}, lambda *_: {})
        db.refresh(run)
        assert run.status == "completed" and "time_to_beat_errors" not in run.summary
    assert game(factory, 1).ttb_normally == 7200 and len(fake.ttb_calls()) == 1
    assert "game_id = (1);" in fake.ttb_calls()[0]  # game 2 has a recent figure


def test_the_backfill_after_a_sync_is_capped(factory, fake, monkeypatch):
    pid, _ = profile_with_games(factory, [(i, "Owned", None) for i in range(1, 8)])
    monkeypatch.setattr(runs, "TTB_BACKFILL_LIMIT", 3)
    with factory() as db:
        run = SyncRun(profile_id=pid, platform="gog", status="queued", summary={})
        db.add(run)
        db.commit()
        runs.run_job(db, run.id, (), {}, lambda *_: {})
    asked = fake.ttb_calls()[0].split("game_id = (")[1].split(")")[0].split(",")
    assert len(asked) == 3


def test_an_igdb_error_during_the_backfill_is_counted_and_does_not_fail_the_sync(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", None)])
    fake.fail = True
    with factory() as db:
        run = SyncRun(profile_id=pid, platform="gog", status="queued", summary={})
        db.add(run)
        db.commit()
        runs.run_job(db, run.id, (), {}, lambda *_: {})
        db.refresh(run)
        assert run.status == "completed" and run.summary["time_to_beat_errors"] == 1
    assert game(factory, 1).ttb_checked_at is None


def test_a_failed_sync_does_not_backfill(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", None)])
    with factory() as db:
        run = SyncRun(profile_id=pid, platform="gog", status="queued", summary={})
        db.add(run)
        db.commit()

        def boom(*_):
            raise RuntimeError("x")

        runs.run_job(db, run.id, (), {}, boom)
        assert db.get(SyncRun, run.id).status == "failed"
    assert fake.ttb_calls() == []


# ---------------------------------------------------------------------------------------------------
# stats


def test_backlog_hours_cover_open_statuses_only(client, factory):
    _, h = profile_with_games(
        factory,
        [
            (1, "Playlist", {"normally": 10}),
            (2, "Wishlist", {"hastily": 4}),  # wished for, not backlog
            (10, "Owned", {"hastily": 4}),  # no main story figure: the rushed time is used
            (3, "Owned", None),  # unknown
            (4, "Finished", {"normally": 100}),
            (5, "Completed", {"normally": 100}),
            (6, "Gave up", {"normally": 100}),
            (7, "Not gonna bother", {"normally": 100}),
            (8, "completed", {"normally": 100}),  # case-insensitive
            (9, "Playlist", {"normally": 100}),  # has a finish date: counted as finished
        ],
        igdb_creds=False,
    )
    with factory() as db:
        from datetime import date

        db.scalar(select(BoardCard).where(BoardCard.igdb_id == 9)).finish_date = date(2024, 1, 1)
        db.commit()
    backlog = client.get("/api/v1/stats", headers=h).json()["backlog"]
    assert backlog == {"hours": 14.0, "games": 2, "unknown": 1}  # 10 h + 4 h; the wishlist is left out


def test_empty_profile_has_an_empty_backlog(client, factory):
    _, h = profile_with_games(factory, [], igdb_creds=False)
    assert client.get("/api/v1/stats", headers=h).json()["backlog"] == {"hours": 0.0, "games": 0, "unknown": 0}


# ---------------------------------------------------------------------------------------------------
# migration


def test_migration_0012_adds_the_columns_like_create_all(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0011_achievement_backfill")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO igdb_games (igdb_id,name,raw_data,fetched_at) VALUES (1,'Old','{}','2026-01-01')")
    alembic("upgrade", "head")
    migrated = create_engine(f"sqlite:///{db_file}")
    fresh = create_engine("sqlite://")
    Base.metadata.create_all(fresh)

    def cols(engine):
        return {c["name"]: (str(c["type"]), c["nullable"]) for c in inspect(engine).get_columns("igdb_games")}

    assert cols(migrated) == cols(fresh)
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT ttb_normally, ttb_checked_at FROM igdb_games").fetchone() == (None, None)
    alembic("downgrade", "0011_achievement_backfill")
    with sqlite3.connect(db_file) as con:
        assert "ttb_normally" not in {r[1] for r in con.execute("PRAGMA table_info(igdb_games)")}
        assert con.execute("SELECT name FROM igdb_games").fetchone() == ("Old",)


def test_games_that_are_not_due_cannot_starve_due_ones(factory, fake):
    now = utcnow()
    specs = [(i, "Owned", {"normally": 2}) for i in range(1, 8)] + [(8, "Owned", None), (9, "Owned", None)]
    pid, _ = profile_with_games(factory, specs)
    with factory() as db:
        for i in range(1, 8):  # figures asked a day ago: fresh, and they sort ahead of the stale ones
            db.get(IGDBGame, i).ttb_checked_at = now - timedelta(days=1)
        db.get(IGDBGame, 8).ttb_checked_at = now - igdb.TTB_RECHECK_UNKNOWN - timedelta(days=1)  # no figure, due
        db.get(IGDBGame, 9).ttb_checked_at = now - igdb.TTB_RECHECK_UNKNOWN + timedelta(days=1)  # no figure, not yet
        db.commit()
        igdb.backfill_time_to_beat(db, pid, limit=1)
    asked = {int(x) for x in fake.ttb_calls()[0].split("game_id = (")[1].split(")")[0].split(",")}
    assert asked == {8}


def test_a_known_figure_is_refreshed_after_ninety_days(factory, fake):
    pid, _ = profile_with_games(factory, [(1, "Owned", {"normally": 2}), (2, "Owned", {"normally": 2})])
    with factory() as db:
        db.get(IGDBGame, 1).ttb_checked_at = utcnow() - igdb.TTB_RECHECK_KNOWN - timedelta(days=1)
        db.get(IGDBGame, 2).ttb_checked_at = utcnow() - igdb.TTB_RECHECK_UNKNOWN - timedelta(days=1)
        db.commit()
        igdb.backfill_time_to_beat(db, pid)
    assert "game_id = (1);" in fake.ttb_calls()[0]
