from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # SQLite by default; any SQLAlchemy URL works (e.g. postgresql+psycopg://user:pass@host/db).
    database_url: str = f"sqlite:///{ROOT / 'data' / 'gamestack.db'}"
    frontend_dist: str = str(ROOT / "frontend" / "dist")
    app_encryption_key: str = ""

    # Instance-wide provider credentials. Profiles may override them with their own in the Sync tab.
    igdb_client_id: str = ""
    igdb_client_secret: str = ""
    steam_api_key: str = ""

    igdb_base_url: str = "https://api.igdb.com/v4"
    twitch_token_url: str = "https://id.twitch.tv/oauth2/token"
    steam_api_url: str = "https://api.steampowered.com"
    # Unofficial PlayStation Network endpoints.
    psn_auth_url: str = "https://ca.account.sony.com"
    psn_api_url: str = "https://m.np.playstation.com"
    psn_graphql_url: str = "https://web.np.playstation.com"
    psn_profile_url: str = "https://us-prof.np.community.playstation.net"
    # Unofficial GOG endpoints (the GOG Galaxy sign-in used by community tools).
    gog_auth_url: str = "https://auth.gog.com"
    gog_embed_url: str = "https://embed.gog.com"
    igdb_cache_ttl_hours: int = 168
    # Requests for a profile start a background sync of each connected store last synced longer ago than
    # this. 0 turns automatic syncing off.
    auto_sync_hours: int = 24
    cors_origins: str = "http://localhost:5173"
    # Interactive API docs (/docs, /openapi.json) are off unless asked for.
    enable_docs: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
