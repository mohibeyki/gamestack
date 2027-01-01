import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


os.umask(0o077)

DEV_DATABASE_URL = "postgresql+psycopg://gamestack:gamestack@127.0.0.1:5433/gamestack"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = DEV_DATABASE_URL

    migration_database_url: str = ""

    serverless: bool = Field(default_factory=lambda: os.getenv("VERCEL") == "1")

    vercel_project_production_url: str = ""
    vercel_url: str = ""
    frontend_dist: str = str(ROOT / "frontend" / "dist")
    app_encryption_key: str = ""

    igdb_client_id: str = ""
    igdb_client_secret: str = ""
    steam_api_key: str = ""

    xbox_client_id: str = ""
    xbox_client_secret: str = ""

    igdb_base_url: str = "https://api.igdb.com/v4"
    twitch_token_url: str = "https://id.twitch.tv/oauth2/token"
    steam_api_url: str = "https://api.steampowered.com"
    store_country: str = "US"

    psn_auth_url: str = "https://ca.account.sony.com"
    psn_api_url: str = "https://m.np.playstation.com"
    psn_graphql_url: str = "https://web.np.playstation.com"
    psn_profile_url: str = "https://us-prof.np.community.playstation.net"

    gog_auth_url: str = "https://auth.gog.com"
    gog_embed_url: str = "https://embed.gog.com"

    cron_secret: str = ""
    igdb_cache_ttl_hours: int = Field(168, ge=0)

    auto_sync_hours: int = Field(24, ge=0)
    cors_origins: str = "http://localhost:5173"

    enable_docs: bool = False
    log_level: str = "INFO"

    gamestack_auth: Literal["accounts", "none"] = "accounts"

    gamestack_signup: Literal["open", "invite"] = "open"

    gamestack_admins: str = ""
    discord_client_id: str = ""
    discord_client_secret: str = ""

    discord_redirect_uri: str = ""

    gamestack_public_origin: str = ""

    gamestack_allowed_hosts: str = "localhost,127.0.0.1,::1"

    gamestack_cookie_secure: bool = True

    gamestack_hsts: bool = False
    discord_auth_url: str = "https://discord.com/oauth2/authorize"
    discord_token_url: str = "https://discord.com/api/oauth2/token"
    discord_api_url: str = "https://discord.com/api"

    steam_openid_url: str = "https://steamcommunity.com/openid/login"

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _postgresql_only(cls, value: str) -> str:
        if not value:
            return value
        for plain in ("postgresql://", "postgres://"):
            if value.startswith(plain):
                value = "postgresql+psycopg://" + value.removeprefix(plain)
        if not value.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must be postgresql+psycopg://user:password@host/dbname")
        return value

    @model_validator(mode="after")
    def _migrate_with_the_main_url_by_default(self):
        self.migration_database_url = self.migration_database_url or self.database_url
        return self

    @field_validator("store_country")
    @classmethod
    def _country_code(cls, value: str) -> str:
        value = value.strip().upper() or "US"
        if len(value) != 2 or not value.isascii() or not value.isalpha():
            raise ValueError("STORE_COUNTRY must be a two-letter country code such as US or DE")
        return value

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_origin(cls, value: str) -> str:
        if "*" in value:
            raise ValueError(
                "CORS_ORIGINS must list exact origins such as https://games.example.com; '*' is not allowed "
                "(leave it unset if only the bundled web app, which is same-origin, calls the API)"
            )
        return value

    @field_validator("log_level")
    @classmethod
    def _known_level(cls, value: str) -> str:
        value = value.upper()
        if value not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
