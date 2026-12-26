import os
import tempfile
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import DBAPIError, OperationalError

from app.config import DEV_DATABASE_URL

_tmp = tempfile.mkdtemp(prefix="gamestack-tests-")
DEFAULT_TEST_DATABASE = "gamestack_test"
POSTGRES_URL = os.environ.get("TEST_DATABASE_URL") or make_url(DEV_DATABASE_URL).set(database=DEFAULT_TEST_DATABASE)
POSTGRES_SCHEMA = f"gamestack_test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}_{uuid.uuid4().hex[:10]}"


def schema_url(base: URL, schema: str) -> str:
    return base.update_query_dict({"options": f"-c search_path={schema}"}).render_as_string(hide_password=False)


def _ensure_database(base: URL) -> None:
    maintenance = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with maintenance.connect() as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": base.database})
            if not exists.scalar():
                conn.execute(text(f'CREATE DATABASE "{base.database}"'))
    except DBAPIError:
        pass
    finally:
        maintenance.dispose()


def _create_schema() -> None:
    base = make_url(POSTGRES_URL)
    _ensure_database(base)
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


os.environ.update(
    {
        "DATABASE_URL": schema_url(make_url(POSTGRES_URL), POSTGRES_SCHEMA),
        "FRONTEND_DIST": f"{_tmp}/no-frontend",
        "APP_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "IGDB_CLIENT_ID": "",
        "IGDB_CLIENT_SECRET": "",
        "STEAM_API_KEY": "",
        "XBOX_CLIENT_ID": "",
        "XBOX_CLIENT_SECRET": "",
        "CORS_ORIGINS": "http://localhost:5173",
        "AUTO_SYNC_HOURS": "0",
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

    _create_schema()
    Base.metadata.create_all(app_engine)
    yield
    app_engine.dispose()
    with app_engine.connect() as conn:
        conn.execute(text("SET lock_timeout = '10s'"))
        conn.execute(text(f"DROP SCHEMA {POSTGRES_SCHEMA} CASCADE"))
        conn.commit()


@pytest.fixture(autouse=True)
def _empty_tables(_app_schema):
    from app.database import Base
    from app.database import engine as app_engine

    tables = [table.name for table in Base.metadata.sorted_tables]
    probe = " UNION ALL ".join(f"SELECT '{name}' WHERE EXISTS (SELECT 1 FROM {name})" for name in tables)
    with app_engine.begin() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        used = [row[0] for row in conn.execute(text(probe))]
        if used:
            conn.execute(text(f"TRUNCATE {', '.join(used)} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    from app import ratelimit

    ratelimit.reset()


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    import httpx

    from app import xbox

    def blocked(*args, **kwargs):
        raise httpx.ConnectError("network is disabled in tests")

    monkeypatch.setattr(httpx, "post", blocked)
    monkeypatch.setattr(httpx, "get", blocked)
    monkeypatch.setattr(httpx, "request", blocked)
    offline = httpx.MockTransport(blocked)
    monkeypatch.setattr(xbox, "http_client", lambda: httpx.Client(transport=offline))


@pytest.fixture(autouse=True)
def _empty_steam_wishlist(monkeypatch):
    from app import steam

    monkeypatch.setattr(steam, "fetch_wishlist", lambda creds: [])


@pytest.fixture
def factory():
    from app.database import SessionLocal

    opened = []

    def tracked():
        opened.append(SessionLocal())
        return opened[-1]

    yield tracked
    for session in opened:
        session.close()


@pytest.fixture
def new_schema():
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


class FakeDiscord:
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
    from tests.fakes import FakeXbox

    settings_env(xbox_client_id="azure-id", xbox_client_secret="azure-secret-zzzz")
    return FakeXbox(monkeypatch)
