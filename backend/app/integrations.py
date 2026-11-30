import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import IntegrationCredential, Profile, SteamAccount, utcnow
from .security import decrypt_secret, encrypt_secret
from .util import parse_time

PLATFORMS = {"steam", "psn", "gog", "nintendo", "xbox"}

# The GOG Galaxy client's own OAuth client id: a public value shared by every open-source GOG client.
GOG_CLIENT_ID = "46899977096215655"


def gog_redirect_uri() -> str:
    """Where GOG's own sign-in page ends up; the token exchange must send the same value."""
    return f"{get_settings().gog_embed_url}/on_login_success?origin=client"


def gog_login_url() -> str:
    """GOG's sign-in page for the Galaxy client, built from the configured (overridable) endpoints."""
    redirect = quote(gog_redirect_uri(), safe="")
    return (
        f"{get_settings().gog_auth_url}/auth?client_id={GOG_CLIENT_ID}&redirect_uri={redirect}"
        "&response_type=code&layout=client2"
    )


def _stored(db: Session, profile_id: int, platform: str) -> dict[str, str]:
    row = db.get(IntegrationCredential, (profile_id, platform))
    return json.loads(decrypt_secret(row.encrypted_payload)) if row else {}


def linked_steam_id(db: Session, profile_id: int) -> str | None:
    return db.scalar(
        select(SteamAccount.steam_id)
        .join(Profile, Profile.user_id == SteamAccount.user_id)
        .where(Profile.id == profile_id)
    )


def credentials_for(db: Session, profile_id: int, platform: str) -> dict[str, str]:
    """A profile's own store credentials.

    Steam's Web API key is a server setting (STEAM_API_KEY), never stored per profile. The profile's Steam account
    is the one linked to its user; only a profile without a user (GAMESTACK_AUTH=none) keeps a typed-in SteamID.
    """
    stored = _stored(db, profile_id, platform)
    if platform == "steam":
        user_id = profile_user_id(db, profile_id)
        steam_id = linked_steam_id(db, profile_id) if user_id is not None else stored.get("steam_id")
        return {
            "api_key": get_settings().steam_api_key,
            "steam_id": steam_id or "",
            # A per-profile choice, on unless switched off.
            "import_wishlist": stored.get("import_wishlist", True) is not False,
        }
    if platform in ("psn", "gog", "nintendo", "xbox"):
        # Personal, so never read from the environment. Holds tokens only, never the NPSSO, GOG code or login link.
        return stored
    raise ValueError("Unknown integration")


def delete_credentials(db: Session, profile_id: int, platform: str, commit: bool = True) -> None:
    row = db.get(IntegrationCredential, (profile_id, platform))
    if row:
        db.delete(row)
        if commit:
            db.commit()


def psn_status(creds: dict[str, Any]) -> dict[str, Any]:
    expires = creds.get("refresh_expires_at")
    configured = False
    expires_out = None
    if creds.get("refresh_token") and expires:
        parsed = parse_time(expires)
        if parsed:
            configured = parsed > datetime.now(timezone.utc)
            expires_out = parsed.astimezone(timezone.utc).isoformat()
    # Sony rejected the stored sign-in on refresh, or it ran out: the user has to paste a new NPSSO.
    needs_reconnect = bool(creds.get("refresh_token")) and (bool(creds.get("needs_reconnect")) or not configured)
    configured = configured and not needs_reconnect
    return {
        "configured": configured,
        "online_id": creds.get("online_id") or None,
        "expires_at": expires_out if configured else None,
        "needs_reconnect": needs_reconnect,
    }


def gog_status(creds: dict[str, Any]) -> dict[str, Any]:
    """GOG refresh tokens carry no known expiry: the sign-in lasts until GOG rejects a refresh."""
    has_token = bool(creds.get("refresh_token"))
    needs_reconnect = has_token and bool(creds.get("needs_reconnect"))
    return {
        "configured": has_token and not needs_reconnect,
        "username": creds.get("username") or None,
        "needs_reconnect": needs_reconnect,
    }


def nintendo_status(creds: dict[str, Any]) -> dict[str, Any]:
    """The session token lasts about two years and carries no expiry here: it works until Nintendo rejects it."""
    has_token = bool(creds.get("session_token"))
    needs_reconnect = has_token and bool(creds.get("needs_reconnect"))
    return {
        "configured": has_token and not needs_reconnect,
        "nickname": creds.get("nickname") or None,
        "needs_reconnect": needs_reconnect,
    }


def xbox_status(creds: dict[str, Any]) -> dict[str, Any]:
    """Microsoft refresh tokens carry no expiry here: the sign-in lasts until Microsoft rejects a refresh."""
    from . import xbox

    has_token = bool(creds.get("refresh_token"))
    needs_reconnect = has_token and bool(creds.get("needs_reconnect"))
    return {
        "configured": has_token and not needs_reconnect and xbox.is_configured(),
        "gamertag": creds.get("gamertag") or None,
        "needs_reconnect": needs_reconnect,
    }


def save_credentials(db: Session, profile_id: int, platform: str, values: dict[str, Any], commit: bool = True) -> None:
    if platform not in PLATFORMS:
        raise ValueError("Unknown integration")
    row = db.get(IntegrationCredential, (profile_id, platform))
    payload = encrypt_secret(json.dumps(values))
    if row:
        row.encrypted_payload = payload
    else:
        db.add(IntegrationCredential(profile_id=profile_id, platform=platform, encrypted_payload=payload))
    if commit:
        db.commit()


def merge_credentials(db: Session, profile_id: int, platform: str, values: dict[str, Any]) -> None:
    """Change some stored values of a profile's credentials row and keep the rest."""
    save_credentials(db, profile_id, platform, {**_stored(db, profile_id, platform), **values})


def integration_status(db: Session, profile_id: int) -> dict[str, dict[str, Any]]:
    steam = credentials_for(db, profile_id, "steam")
    steam_id = steam["steam_id"]
    return {
        "psn": psn_status(credentials_for(db, profile_id, "psn")),
        "gog": {**gog_status(credentials_for(db, profile_id, "gog")), "login_url": gog_login_url()},
        "nintendo": nintendo_status(credentials_for(db, profile_id, "nintendo")),
        "xbox": xbox_status(credentials_for(db, profile_id, "xbox")),
        "steam": {
            "configured": bool(steam["api_key"] and steam_id),
            "steam_id_hint": ("••••" + steam_id[-4:]) if steam_id else None,
            "linked": linked_steam_id(db, profile_id) is not None,
            "import_wishlist": steam["import_wishlist"],
        },
    }


def link_connection(
    db: Session, model: Any, key_column: str, user_id: int, key: str, fields: dict[str, Any], taken: Exception
) -> None:
    """Point the user's single link row of `model` at the external account `key` (no commit).
    Raises `taken` when another user has that account."""
    owner = db.scalar(select(model.user_id).where(getattr(model, key_column) == key))
    if owner is not None and owner != user_id:
        raise taken
    row = db.scalar(select(model).where(model.user_id == user_id))
    if row is None:
        row = model(user_id=user_id, **{key_column: key})
        db.add(row)
    elif getattr(row, key_column) != key:
        setattr(row, key_column, key)
        row.linked_at = utcnow()
    for name, value in fields.items():
        setattr(row, name, value)
    db.flush()


def profile_user_id(db: Session, profile_id: int) -> int | None:
    return db.scalar(select(Profile.user_id).where(Profile.id == profile_id))
