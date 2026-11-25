import pytest
from fakehttp import Router
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, igdb
from app.database import Base
from app.integrations import save_credentials
from app.models import IGDBQueryCache, Profile
from probes import igdb_probe

SECRET = "twitch-secret-abcdef"


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(igdb, "_MIN_INTERVAL", 0)
    with factory() as db:
        db.add(Profile(id=1, name="Alice", name_key="alice"))
        db.commit()
        save_credentials(db, 1, "igdb", {"client_id": "client-id-1234", "client_secret": SECRET})
    return factory


def games(*names):
    return lambda kw: [{"id": 100 + i, "name": n} for i, n in enumerate(names) if n in kw["content"]]


@pytest.fixture
def router(monkeypatch, factory):
    monkeypatch.setattr("time.sleep", lambda s: None)
    r = Router(monkeypatch)
    r.on("POST", "oauth2/token", {"access_token": "bearer-xyz-123456", "expires_in": 3600})
    r.on(
        "POST",
        "/external_game_sources",
        [{"id": 1, "name": "Steam"}, {"id": 5, "name": "GOG"}, {"id": 36, "name": "PlayStation Store US"}],
    )
    r.on(
        "POST",
        "/external_games",
        [{"uid": "1495134320", "game": {"id": 1942, "name": "The Witcher 3: Wild Hunt"}, "external_game_source": 5}],
    )
    r.on("POST", "/games", games("The Witcher 3: Wild Hunt", "Elden Ring", "Hades", "Celeste"))
    r.on("POST", "/game_time_to_beats", [
        {"game_id": 100, "hastily": 100000, "normally": 200000, "completely": 400000, "count": 50},
        {"game_id": 101, "hastily": 150000, "normally": 200000, "completely": 300000, "count": 80},
    ])  # fmt: skip
    r.on("POST", "/release_dates", [{"human": "2027", "date": 1800000000, "date_format": 2, "game": {"name": "X"}}])
    return r


def test_all_assumptions_pass_and_nothing_secret_printed(router, factory, capsys, tmp_path):
    assert igdb_probe.main(["--profile", "Alice", "--save", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "uid is the GOG product id" in out and "values are seconds" in out
    assert SECRET not in out and "bearer-xyz-123456" not in out and "FAIL" not in out
    assert all(SECRET not in p.read_text() for p in tmp_path.glob("*.json"))
    with factory() as db:  # the app's query cache is untouched
        assert db.query(IGDBQueryCache).count() == 0


def test_hours_instead_of_seconds_fails(router, capsys):
    router.routes = [r for r in router.routes if "/game_time_to_beats" not in r[1]]
    router.on(
        "POST", "/game_time_to_beats", [{"game_id": 100, "hastily": 30, "normally": 50, "completely": 100, "count": 5}]
    )
    assert igdb_probe.main(["--profile", "Alice"]) == 1
    assert "do not look like seconds" in capsys.readouterr().out


def test_wrong_source_name_or_missing_gog_row_fails(router, capsys):
    router.routes = [r for r in router.routes if "/external_game" not in r[1]]
    router.on(
        "POST",
        "/external_game_sources",
        [{"id": 1, "name": "Steam"}, {"id": 5, "name": "Epic"}, {"id": 36, "name": "PlayStation Store US"}],
    )
    router.on("POST", "/external_games", [])
    assert igdb_probe.main(["--profile", "Alice"]) == 1
    out = capsys.readouterr().out
    assert "EXTERNAL_GOG = 5 is 'Epic'" in out


def test_unknown_date_format_fails(router, capsys):
    router.routes = [r for r in router.routes if "/release_dates" not in r[1]]
    router.on("POST", "/release_dates", [{"human": "?", "date": 1, "date_format": 42}])
    assert igdb_probe.main(["--profile", "Alice"]) == 1


def test_missing_credentials(factory, monkeypatch, capsys):
    with factory() as db:
        save_credentials(db, 1, "igdb", {})
    assert igdb_probe.main(["--profile", "Alice"]) == 2
    assert igdb_probe.main(["--profile", "Nobody"]) == 2
