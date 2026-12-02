"""Isolate the suite from the developer's real database, credentials and identity settings.

This must run before `app` is imported, because the engine and settings are built at import time.
"""

import os
import tempfile
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import OperationalError

from app.config import DEV_DATABASE_URL

_tmp = tempfile.mkdtemp(prefix="gamestack-tests-")
POSTGRES_URL = os.environ.get("TEST_DATABASE_URL") or DEV_DATABASE_URL
POSTGRES_SCHEMA = f"gamestack_test_{uuid.uuid4().hex[:10]}"


def schema_url(base: URL, schema: str) -> str:
    return base.update_query_dict({"options": f"-c search_path={schema}"}).render_as_string(hide_password=False)


def _test_database_url() -> str:
    """A schema made for this run in the PostgreSQL server (dropped at the end)."""
    base = make_url(POSTGRES_URL)
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"CREATE SCHEMA {POSTGRES_SCHEMA}"))
    except OperationalError as error:
        raise SystemExit(
            f"Cannot reach the test PostgreSQL server ({error.orig}). Run `just db`, or set TEST_DATABASE_URL."
        ) from error
    finally:
        admin.dispose()
    return schema_url(base, POSTGRES_SCHEMA)


os.environ.update(
    {
        "DATABASE_URL": _test_database_url(),
        "FRONTEND_DIST": f"{_tmp}/no-frontend",
        "APP_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "IGDB_CLIENT_ID": "",
        "IGDB_CLIENT_SECRET": "",
        "STEAM_API_KEY": "",
        "XBOX_CLIENT_ID": "",
        "XBOX_CLIENT_SECRET": "",
        "CORS_ORIGINS": "http://localhost:5173",
        # Automatic syncing is exercised explicitly in test_auto_sync.py.
        "AUTO_SYNC_HOURS": "0",
        # Most tests exercise the app itself, not sign-in; test_auth.py switches Discord mode on.
        "GAMESTACK_AUTH": "none",
        "GAMESTACK_ALLOWED_HOSTS": "localhost,127.0.0.1,::1",
        "GAMESTACK_SIGNUP": "open",
        "GAMESTACK_ADMINS": "",
        "GAMESTACK_PUBLIC_ORIGIN": "",
        "DISCORD_REDIRECT_URI": "",
        "DISCORD_CLIENT_ID": "",
        "DISCORD_CLIENT_SECRET": "",
        "GAMESTACK_COOKIE_SECURE": "true",
    }
)

from urllib.parse import parse_qs  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tests.helpers import ALICE, BOB, EVE, sign_in  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _app_schema():
    from app.database import Base
    from app.database import engine as app_engine

    Base.metadata.create_all(app_engine)
    yield
    app_engine.dispose()
    with app_engine.connect() as conn:
        conn.execute(text("SET lock_timeout = '10s'"))
        conn.execute(text(f"DROP SCHEMA {POSTGRES_SCHEMA} CASCADE"))
        conn.commit()


@pytest.fixture(autouse=True)
def _empty_tables(_app_schema):
    """Every test starts with empty tables and restarted ids."""
    from app.database import Base
    from app.database import engine as app_engine

    names = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with app_engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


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
    """A session factory over the emptied test schema."""
    from app.database import SessionLocal

    opened = []

    def tracked():
        opened.append(SessionLocal())
        return opened[-1]

    yield tracked
    for session in opened:  # an unclosed session would keep its locks
        session.close()


@pytest.fixture
def new_schema():
    """Makes new, empty schemas in the test server and returns a URL into each; they are dropped afterwards."""
    base = make_url(POSTGRES_URL)
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    names = []

    def make() -> str:
        names.append(f"gamestack_extra_{uuid.uuid4().hex[:10]}")
        with admin.connect() as conn:
            conn.execute(text(f"CREATE SCHEMA {names[-1]}"))
        return schema_url(base, names[-1])

    yield make
    with admin.connect() as conn:
        for name in names:
            conn.execute(text(f"DROP SCHEMA {name} CASCADE"))
    admin.dispose()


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


# --- accounts mode: a mocked Discord and signed-in browsers (used by test_auth.py and test_accounts.py) ---------


class FakeDiscord:
    """Stands in for discord.com: the token endpoint and /users/@me, over httpx's MockTransport."""

    def __init__(self):
        self.users = {
            ALICE: {"id": ALICE, "username": "alice", "global_name": "Alice A", "avatar": "abc123"},
            BOB: {"id": BOB, "username": "bob", "avatar": None},
            EVE: {"id": EVE, "username": "eve"},
        }
        self.signing_in = ALICE
        self.token_status = 200
        self.token_requests = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth2/token"):
            self.token_requests.append(parse_qs(request.content.decode()))
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "secret upstream words"})
            return httpx.Response(200, json={"access_token": f"token-for-{self.signing_in}"})
        assert request.url.path.endswith("/users/@me")
        assert request.headers["authorization"] == f"Bearer token-for-{self.signing_in}"
        return httpx.Response(200, json=self.users[self.signing_in])


@pytest.fixture
def discord(settings_env, monkeypatch):
    from app import auth

    settings_env(
        gamestack_auth="accounts",
        discord_client_id="client-id",
        discord_client_secret="client-secret",
        gamestack_public_origin="http://localhost:8000",
        gamestack_admins=f"discord:{ALICE}",
        gamestack_cookie_secure="false",
    )
    fake = FakeDiscord()
    monkeypatch.setattr(auth, "_http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handler)))
    auth._pending.clear()
    return fake


@pytest.fixture
def make_client(factory):
    from app import main
    from app.database import get_db

    clients = []

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override

    def make():
        c = TestClient(main.app, base_url="http://localhost", follow_redirects=False)
        c.__enter__()
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)
    main.app.dependency_overrides.clear()


@pytest.fixture
def alice(discord, make_client):
    client = make_client()
    assert sign_in(client, discord).status_code == 302
    return client


@pytest.fixture
def bob(discord, make_client, alice):
    client = make_client()
    assert sign_in(client, discord, BOB).status_code == 302
    return client


@pytest.fixture
def xbox(discord, settings_env, monkeypatch):
    """The server owns an Azure app, and Microsoft and Xbox Live are faked."""
    from tests.fakes import FakeXbox

    settings_env(xbox_client_id="azure-id", xbox_client_secret="azure-secret-zzzz")
    return FakeXbox(monkeypatch)
