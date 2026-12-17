import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]

# Files the app and its commands create are private to the user running them. Every entry point imports this module,
# so this is the one place that sets it.
os.umask(0o077)

DEV_DATABASE_URL = "postgresql+psycopg://gamestack:gamestack@127.0.0.1:5433/gamestack"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # postgresql+psycopg://user:pass@host/db. The default is the `db` service of docker-compose.yml on 127.0.0.1:5433.
    database_url: str = DEV_DATABASE_URL
    # Neon: DATABASE_URL is the pooled URL (PgBouncer); migrations need the direct one. Empty means DATABASE_URL.
    migration_database_url: str = ""
    # Vercel functions: one short-lived connection per request, no connection pool.
    serverless: bool = Field(default_factory=lambda: os.getenv("VERCEL") == "1")
    # Vercel sets this (a bare host name) on every deployment; it is allowed as a Host on Vercel only.
    vercel_project_production_url: str = ""
    frontend_dist: str = str(ROOT / "frontend" / "dist")
    app_encryption_key: str = ""

    # Instance-wide provider credentials. Accounts may override them with their own in the Sync tab.
    igdb_client_id: str = ""
    igdb_client_secret: str = ""
    steam_api_key: str = ""
    # The Azure app that Xbox sign-in and the Xbox library use (see docs/DEPLOYMENT.md). Server-wide, never per user.
    xbox_client_id: str = ""
    xbox_client_secret: str = ""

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
    # The scheduled job (Vercel Schedules) sends this as `Authorization: Bearer ...` to refresh Upcoming. Empty: off.
    cron_secret: str = ""
    igdb_cache_ttl_hours: int = Field(168, ge=0)
    # Requests for a library start a background sync of each connected store last synced longer ago than
    # this. 0 turns automatic syncing off.
    auto_sync_hours: int = Field(24, ge=0)
    cors_origins: str = "http://localhost:5173"
    # Interactive API docs (/docs, /openapi.json) are off unless asked for.
    enable_docs: bool = False
    log_level: str = "INFO"

    # Accounts. "accounts" (default) needs a sign-in for every /api route; "none"
    # turns that off and is only accepted when every allowed host is loopback (see auth.validate_auth_config).
    gamestack_auth: Literal["accounts", "none"] = "accounts"
    # Who may create an account: "open" (any Discord, Steam or Xbox sign-in) or "invite" (only with an invite).
    # Existing accounts always sign in.
    gamestack_signup: Literal["open", "invite"] = "open"
    # Comma-separated "discord:<id>" / "steam:<17-digit id>": accounts with a linked identity listed here are admins.
    gamestack_admins: str = ""
    discord_client_id: str = ""
    discord_client_secret: str = ""
    # Defaults to <GAMESTACK_PUBLIC_ORIGIN>/api/auth/discord/callback; must match the redirect registered with Discord.
    discord_redirect_uri: str = ""
    # The origin users type into the browser (https://games.example.com). Required with sign-in: it is the Steam realm
    # and return URL and the base of Discord's redirect and of invite links. Also trusted for the CSRF Origin check.
    gamestack_public_origin: str = ""
    # Host names the server answers to (DNS rebinding defence); the hosts of the redirect URI and public origin
    # are added automatically.
    gamestack_allowed_hosts: str = "localhost,127.0.0.1,::1"
    # The session cookie is Secure unless this is false (plain-HTTP local development).
    gamestack_cookie_secure: bool = True
    # Send Strict-Transport-Security on every answer. It is always sent for requests that arrive as https (directly,
    # or behind a proxy that uvicorn's --proxy-headers trusts); set this when TLS ends at a proxy it does not trust.
    gamestack_hsts: bool = False
    discord_auth_url: str = "https://discord.com/oauth2/authorize"
    discord_token_url: str = "https://discord.com/api/oauth2/token"
    discord_api_url: str = "https://discord.com/api"
    # Steam sign-in is OpenID 2.0: no registration or secret. Overridable for tests like the Discord URLs.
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
