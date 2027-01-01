import os
import tempfile
import uuid

from cryptography.fernet import Fernet
from sqlalchemy.engine import URL, make_url

from app.config import DEV_DATABASE_URL

_tmp = tempfile.mkdtemp(prefix="gamestack-tests-")
DEFAULT_TEST_DATABASE = "gamestack_test"
POSTGRES_URL = os.environ.get("TEST_DATABASE_URL") or make_url(DEV_DATABASE_URL).set(database=DEFAULT_TEST_DATABASE)
POSTGRES_SCHEMA = f"gamestack_test_{os.environ.get('PYTEST_XDIST_WORKER', 'main')}_{uuid.uuid4().hex[:10]}"


def schema_url(base: URL, schema: str) -> str:
    return base.update_query_dict({"options": f"-c search_path={schema}"}).render_as_string(hide_password=False)


os.environ.update(
    {
        "DATABASE_URL": schema_url(make_url(POSTGRES_URL), POSTGRES_SCHEMA),
        "MIGRATION_DATABASE_URL": "",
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
