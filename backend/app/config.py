from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # SQLite by default; any SQLAlchemy URL works (e.g. postgresql+psycopg://user:pass@host/db).
    database_url: str = f"sqlite:///{ROOT / 'data' / 'backlogg.db'}"
    frontend_dist: str = str(ROOT / "frontend" / "dist")
    app_encryption_key: str = ""

    # Instance-wide provider credentials. Users may override them with their own in the Sync tab.
    igdb_client_id: str = ""
    igdb_client_secret: str = ""
    steam_api_key: str = ""
    # Only used in single-user mode (no USER_HEADER); a SteamID is personal and never shared between users.
    steam_id: str = ""

    igdb_base_url: str = "https://api.igdb.com/v4"
    twitch_token_url: str = "https://id.twitch.tv/oauth2/token"
    steam_api_url: str = "https://api.steampowered.com"
    igdb_cache_ttl_hours: int = 168
    cors_origins: str = "http://localhost:5173"

    # --- Multi-user identity (no login in this app) -------------------------------------------------
    # Backlogg has no authentication. In multi-user mode it trusts an identity header set by the
    # reverse proxy / SSO gateway in front of it (oauth2-proxy, Authelia, Cloudflare Access, Tailscale
    # serve, ...). Leave USER_HEADER empty for single-user mode: everything belongs to DEFAULT_USER.
    user_header: str = ""
    # Optional but strongly recommended: a secret the proxy adds to every request, so the identity
    # header cannot be forged by anything that can reach the app directly.
    trusted_proxy_secret: str = ""
    proxy_secret_header: str = "X-Backlogg-Proxy-Secret"
    # Comma-separated identities allowed to use the app. Empty means any identity the proxy vouches for.
    allowed_users: str = ""
    # Owner of single-user data, and of pre-existing data when upgrading from the single-user schema.
    default_user: str = "local"
    # Interactive API docs (/docs, /openapi.json) are off unless asked for: they are served without identity.
    enable_docs: bool = False

    @property
    def multi_user(self) -> bool:
        return bool(self.user_header.strip())

    @property
    def allowed_user_set(self) -> set[str]:
        return {item.strip().casefold() for item in self.allowed_users.split(",") if item.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
