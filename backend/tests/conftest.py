"""Isolate the suite from the developer's real database, credentials and identity settings.

This must run before `app` is imported, because the engine and settings are built at import time.
"""

import os
import tempfile

from cryptography.fernet import Fernet

_tmp = tempfile.mkdtemp(prefix="gamestack-tests-")
os.environ.update(
    {
        "DATABASE_URL": f"sqlite:///{_tmp}/app.db",
        "FRONTEND_DIST": f"{_tmp}/no-frontend",
        "APP_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "IGDB_CLIENT_ID": "",
        "IGDB_CLIENT_SECRET": "",
        "STEAM_API_KEY": "",
        "CORS_ORIGINS": "http://localhost:5173",
        # Automatic syncing is exercised explicitly in test_auto_sync.py.
        "AUTO_SYNC_HOURS": "0",
        # Most tests exercise the app itself, not sign-in; test_auth.py switches Discord mode on.
        "GAMESTACK_AUTH": "none",
        "GAMESTACK_ALLOWED_HOSTS": "localhost,127.0.0.1,::1",
        "GAMESTACK_DISCORD_ALLOWED_IDS": "",
        "GAMESTACK_PUBLIC_ORIGIN": "",
        "DISCORD_REDIRECT_URI": "",
        "DISCORD_CLIENT_ID": "",
        "DISCORD_CLIENT_SECRET": "",
        "GAMESTACK_COOKIE_SECURE": "true",
    }
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _app_schema():
    from app.database import Base
    from app.database import engine as app_engine

    Base.metadata.create_all(app_engine)
    yield


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every test starts with empty limiter buckets (they are keyed by the test client's one address)."""
    from app import ratelimit

    ratelimit.reset()


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """A test that forgets to mock IGDB or a store must fail, never reach out."""
    import httpx

    def blocked(*args, **kwargs):
        raise httpx.ConnectError("network is disabled in tests")

    monkeypatch.setattr(httpx, "post", blocked)
    monkeypatch.setattr(httpx, "get", blocked)


@pytest.fixture(autouse=True)
def _empty_steam_wishlist(monkeypatch):
    """Steam syncs fetch the wishlist after the owned games; tests of other things see an empty one.
    test_steam_wishlist.py patches the HTTP layer or this function itself."""
    from app import steam

    monkeypatch.setattr(steam, "fetch_wishlist", lambda creds: [])


@pytest.fixture
def factory():
    """A session factory over a fresh in-memory database."""
    from app.database import Base

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def session_factory(factory):
    return factory


@pytest.fixture
def client(factory):
    """The API over the per-test database; no profile is chosen."""
    from app import main
    from app.database import get_db

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    with TestClient(main.app, base_url="http://localhost") as c:
        yield c
    main.app.dependency_overrides.clear()


@pytest.fixture
def settings_env(monkeypatch):
    from app.config import get_settings

    def apply(**values):
        for key, value in values.items():
            monkeypatch.setenv(key.upper(), value)
        get_settings.cache_clear()

    yield apply
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def no_background(monkeypatch):
    """Queued sync runs stay queued; the test runs them itself."""
    from app import main

    monkeypatch.setattr(main, "_run_sync_task", lambda run_id: None)


@pytest.fixture
def fake_psn(monkeypatch):
    from app import psn
    from tests.fakes import FakePSN

    f = FakePSN()
    monkeypatch.setattr(psn.httpx, "request", f)
    return f


@pytest.fixture
def fake_gog(monkeypatch):
    from app import gog
    from tests.fakes import FakeGOG

    f = FakeGOG()
    monkeypatch.setattr(gog.httpx, "request", f)
    return f


@pytest.fixture
def steam_fake(monkeypatch):
    from app import steam
    from tests.fakes import FakeSteam
    from tests.helpers import CREDS

    f = FakeSteam()
    monkeypatch.setattr(steam.httpx, "get", f)
    monkeypatch.setattr(steam, "credentials_for", lambda *_: CREDS)
    return f
