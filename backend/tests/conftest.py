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
    }
)

import pytest  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _app_schema():
    from app.database import Base
    from app.database import engine as app_engine

    Base.metadata.create_all(app_engine)
    yield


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
