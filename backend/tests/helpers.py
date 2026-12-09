"""Small helpers shared by the test modules: profiles, board seeds, playtime and achievement rows."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import create_engine, func, inspect, select

from app import activity, runs
from app.board import create_profile
from app.database import get_db
from app.integrations import credentials_for, save_credentials
from app.models import (
    Achievement,
    BoardCard,
    BoardColumn,
    IGDBGame,
    Profile,
    SteamLibraryItem,
    SyncRun,
)
from app.runs import Phase, SyncSpec
from app.stores import STORES_BY_NAME

BACKEND = Path(__file__).resolve().parents[1]
ALICE, BOB, EVE = "111111111111111111", "222222222222222222", "333333333333333333"  # Discord user ids


def new_profile(client):
    """The library of a `none`-mode client (the first request creates it unless a test already did), as
    (profile id, headers); there are no headers any more, the empty dict keeps call sites uniform."""
    assert client.get("/api/v1/board").status_code == 200
    gen = client.app.dependency_overrides[get_db]()
    db = next(gen)
    try:
        return db.scalar(select(func.min(Profile.id))), {}
    finally:
        gen.close()


def other_profile(factory):
    """Another library row, to check that the client's own (the lowest id) never shows it."""
    with factory() as db:
        profile = create_profile(db, None)
        db.commit()
        return profile.id


def make_profile(db, statuses=("Backlog", "Finished")):
    profile = Profile()
    db.add(profile)
    db.flush()
    columns = [BoardColumn(profile_id=profile.id, name=n, position=(i + 1) * 1024) for i, n in enumerate(statuses)]
    db.add_all(columns)
    db.flush()
    return profile, columns


def add_card(db, profile, column, igdb_id, name, **fields):
    if not db.get(IGDBGame, igdb_id):
        db.add(
            IGDBGame(
                igdb_id=igdb_id, name=name, slug=name.lower(), raw_data={}, cover_url=f"//images.igdb.com/{igdb_id}"
            )
        )
        db.flush()
    db.add(BoardCard(profile_id=profile.id, igdb_id=igdb_id, column_id=column.id, position=1024, **fields))


def seed_board(factory, client):
    with factory() as db:
        user = Profile()
        db.add(user)
        db.flush()
        wishlist = BoardColumn(profile_id=user.id, name="Wishlist", position=1024)
        owned = BoardColumn(profile_id=user.id, name="Owned", position=2048)
        completed = BoardColumn(profile_id=user.id, name="Completed", position=3072)
        db.add_all([wishlist, owned, completed])
        db.flush()
        first = IGDBGame(igdb_id=101, name="Alpha", slug="alpha", raw_data={})
        second = IGDBGame(igdb_id=102, name="Beta", slug="beta", raw_data={})
        third = IGDBGame(igdb_id=103, name="Gamma", slug="gamma", raw_data={})
        db.add_all([first, second, third])
        db.flush()
        db.add_all(
            [
                BoardCard(profile_id=user.id, igdb_id=101, column_id=wishlist.id, position=1024),
                BoardCard(profile_id=user.id, igdb_id=102, column_id=wishlist.id, position=2048),
                BoardCard(profile_id=user.id, igdb_id=103, column_id=owned.id, position=1024),
            ]
        )
        db.commit()
        return wishlist.id, owned.id, completed.id


NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


def at(days_ago, hour=12):
    day = (NOW - timedelta(days=days_ago)).date()
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


def record(factory, pid, items, when, store="steam"):
    with factory() as db:
        added = activity.record_snapshots(db, pid, store, items, when)
        db.commit()
        return added


def game(factory, igdb_id, name=None):
    with factory() as db:
        db.add(
            IGDBGame(
                igdb_id=igdb_id,
                name=name or f"Game {igdb_id}",
                cover_url=f"//images.igdb.com/{igdb_id}.jpg",
                raw_data={},
            )
        )
        db.commit()


def steam_item(factory, pid, app_id, igdb_id=None):
    with factory() as db:
        db.add(SteamLibraryItem(profile_id=pid, app_id=app_id, source_title=f"App {app_id}", igdb_id=igdb_id))
        db.commit()


def utc(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


def add_game(factory, igdb_id, name=None, genres=()):
    with factory() as db:
        db.add(
            IGDBGame(
                igdb_id=igdb_id,
                name=name or f"Game {igdb_id}",
                cover_url=f"//images.igdb.com/{igdb_id}.jpg",
                raw_data={"genres": [{"id": i, "name": g} for i, g in enumerate(genres)]},
            )
        )
        db.commit()


def trophies(factory, pid, store, key, item, rows):
    """rows: (id, earned_at or None, trophy_type, rarity)."""
    with factory() as db:
        for ach_id, when, kind, rarity in rows:
            db.add(
                Achievement(
                    profile_id=pid,
                    store=store,
                    item_key=item,
                    game_key=key,
                    achievement_id=ach_id,
                    name=ach_id,
                    earned=when is not None,
                    earned_at=when,
                    trophy_type=kind,
                    rarity=rarity,
                )  # fmt: skip
            )
        db.commit()


CREDS = {"api_key": "x", "steam_id": "1"}


def seed_library(factory, pid, igdb_id=500, *, steam_app="10"):
    """A matched Steam item with achievements, for read-only API tests."""
    with factory() as db:
        if not db.get(IGDBGame, igdb_id):
            db.add(
                IGDBGame(
                    igdb_id=igdb_id, name=f"Game {igdb_id}", cover_url="//images.igdb.com/t_thumb/x.jpg", raw_data={}
                )
            )
        db.add(SteamLibraryItem(profile_id=pid, app_id=steam_app, source_title="Hades", igdb_id=igdb_id, raw_data={}))
        db.commit()


def t(day):
    from datetime import datetime, timezone

    return datetime(2026, 3, day, 12, tzinfo=timezone.utc)


def put(factory, pid, items, *, store="steam", key="10", game_key=None):
    from app.achievements import replace_achievements

    with factory() as db:
        replace_achievements(db, pid, store, key, game_key or key, items)
        db.commit()


def ach(i, name, *, earned=False, at=None, rarity=None, hidden=False, **extra):
    return {"achievement_id": i, "name": name, "description": f"{name} text", "hidden": hidden, "earned": earned,
            "earned_at": at, "rarity": rarity, **extra}  # fmt: skip


def alembic(database_url, *args):
    """Run an Alembic command (`alembic(url, "upgrade", "head")` style) in-process against a database URL."""
    from alembic.config import Config

    from alembic import command
    from app.config import get_settings

    cfg = Config()  # no ini file: Alembic must not reconfigure the test run's logging
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    get_settings.cache_clear()
    try:
        getattr(command, args[0])(cfg, *args[1:])
    finally:
        os.environ["DATABASE_URL"] = previous
        get_settings.cache_clear()


class RawConnection:
    """Plain SQL for migration tests, with `?` placeholders. The transaction commits when the block ends."""

    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, params=()):
        return self.connection.exec_driver_sql(sql.replace("?", "%s"), tuple(params))


@contextmanager
def raw(database_url):
    engine = create_engine(database_url)
    try:
        with engine.begin() as connection:
            yield RawConnection(connection)
    finally:
        engine.dispose()


def column_names(database_url, table):
    engine = create_engine(database_url)
    try:
        return {column["name"] for column in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def table_exists(database_url, table):
    engine = create_engine(database_url)
    try:
        return inspect(engine).has_table(table)
    finally:
        engine.dispose()


# --- accounts mode ---


def sign_in(client, discord, discord_id=ALICE, state=None):
    discord.signing_in = discord_id
    login = client.get("/api/auth/discord/login")
    assert login.status_code == 302
    sent = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    return client.get("/api/auth/discord/callback", params={"code": "the-code", "state": state or sent})


def xbox_sign_in(client, query="", state=None):
    """Sign in with (or, with query "?link=true", link) the Xbox account the fake Microsoft answers for."""
    login = client.get(f"/api/auth/xbox/login{query}")
    assert login.status_code == 302
    sent = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    return client.get("/api/auth/xbox/callback", params={"code": "xbox-code-1111", "state": state or sent})


def error_of(response):
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query).get("auth_error", [None])[0]


def profile_of(factory, client):
    """The profile id of the signed-in account behind an accounts-mode client."""
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    with factory() as db:
        return db.scalar(select(Profile.id).where(Profile.user_id == user_id))


def expire_ephemeral_state(key_prefix: str = "") -> None:
    from sqlalchemy import text

    from app.database import SessionLocal

    with SessionLocal() as db:
        db.execute(
            text("UPDATE ephemeral_state SET expires_at = now() - interval '1 second' WHERE key LIKE :prefix"),
            {"prefix": f"{key_prefix}%"},
        )
        db.commit()


def fake_store(monkeypatch, *phase_fns, user_errors=(), count_keys=()):
    """Register the platform "fake", whose sync is the given phases (functions of a StepContext)."""
    phases = tuple(Phase(f"phase{i}", f"Phase {i}", fn) for i, fn in enumerate(phase_fns))
    monkeypatch.setitem(STORES_BY_NAME, "fake", SimpleNamespace(sync=SyncSpec(count_keys, user_errors, phases)))


def queue_run(factory, profile_id=None, platform="fake", **fields):
    """A queued SyncRun (of a new profile unless one is given); returns its id."""
    with factory() as db:
        if profile_id is None:
            profile = Profile()
            db.add(profile)
            db.flush()
            profile_id = profile.id
        run = SyncRun(profile_id=profile_id, platform=platform, status="queued", summary={}, **fields)
        db.add(run)
        db.commit()
        return run.id


class TickClock:
    """A clock that moves one second on every reading, so a budget of 1.5 seconds allows one item per step."""

    now = 0.0

    def __call__(self):
        self.now += 1
        return self.now


def run_in_steps(factory, run_id, budget):
    """Drives the run with a `budget` of seconds per step on a `TickClock`; returns the number of steps."""
    clock, steps = TickClock(), 0
    with factory() as db:
        while db.get(SyncRun, run_id, populate_existing=True).status in ("queued", "running"):
            claimed = runs.claim(db, run_id=run_id)
            assert claimed
            runs.advance(db, claimed.run_id, claimed.token, budget, clock)
            steps += 1
            assert steps < 1000
    return steps


def library_snapshot(factory, profile_id, *models):
    """The stored rows of the profile without ids and times, and its cards, in a fixed order."""
    with factory() as db:
        rows = [
            sorted(
                repr(
                    {
                        c.name: getattr(row, c.name)
                        for c in model.__table__.columns
                        if c.name != "profile_id" and not c.name.endswith("_at")
                    }
                )
                for row in db.scalars(select(model).where(model.profile_id == profile_id))
            )
            for model in models
        ]
        cards = db.execute(
            select(BoardCard.igdb_id, BoardColumn.name)
            .join(BoardColumn, BoardCard.column_id == BoardColumn.id)
            .where(BoardCard.profile_id == profile_id)
            .order_by(BoardCard.igdb_id)
        ).all()
    return rows, [tuple(card) for card in cards]


def assert_steps_equal_one_run(factory, platform, connected_profile_id, *models):
    """Syncs two copies of a connected profile, one without a budget and one in one-item steps; the stored rows, the
    cards and the summary must be the same. Set up the store's fakes first."""
    outcomes = []
    for budget in (None, 1.5):
        with factory() as db:
            profile_id = create_profile(db, None).id
            save_credentials(db, profile_id, platform, credentials_for(db, connected_profile_id, platform))
        run_id = queue_run(factory, profile_id, platform=platform)
        steps = run_in_steps(factory, run_id, budget) if budget else _run_unlimited(factory, run_id)
        with factory() as db:
            run = db.get(SyncRun, run_id)
            assert run.status == "completed", run.error_message
            outcomes.append((steps, run.summary, library_snapshot(factory, profile_id, *models)))
    (_, summary_all, library_all), (steps, summary_steps, library_steps) = outcomes
    assert steps > 3
    assert summary_steps == summary_all
    assert library_steps == library_all


def _run_unlimited(factory, run_id):
    with factory() as db:
        runs.run_sync(db, run_id)
    return 1
