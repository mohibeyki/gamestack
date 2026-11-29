import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import IntegrationCredential, Profile, utcnow
from .security import decrypt_secret, encrypt_secret
from .util import parse_time

PLATFORMS = {"igdb", "steam", "psn", "gog", "nintendo"}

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


def credentials_for(db: Session, profile_id: int, platform: str) -> dict[str, str]:
    """A profile's own credentials, falling back to the instance-wide ones from the environment.

    The IGDB app credentials and the Steam Web API key can be shared by every profile. A SteamID is
    personal, so it is only ever stored per profile.
    """
    settings = get_settings()
    stored = _stored(db, profile_id, platform)
    if platform == "igdb":
        return {
            "client_id": stored.get("client_id") or settings.igdb_client_id,
            "client_secret": stored.get("client_secret") or settings.igdb_client_secret,
        }
    if platform == "steam":
        return {
            "api_key": stored.get("api_key") or settings.steam_api_key,
            "steam_id": stored.get("steam_id", ""),
            # A per-profile choice, on unless switched off.
            "import_wishlist": stored.get("import_wishlist", True) is not False,
        }
    if platform in ("psn", "gog", "nintendo"):
        # Personal, so never read from the environment. Holds tokens only, never the NPSSO, GOG code or login link.
        return stored
    raise ValueError("Unknown integration")


def connect_linked_steam(db: Session, user_id: int, steam_id: str) -> bool:
    """A Steam identity was linked or used to sign in: give the user's profile that SteamID, unless it already has
    a Steam connection (never overwritten). The Steam Web API needs a key too, so this only completes the
    connection when the server has a shared key (STEAM_API_KEY); otherwise the Sync tab offers the linked SteamID
    in its connect form and the user adds their own key."""
    if not get_settings().steam_api_key:
        return False
    profile_id = db.scalar(select(Profile.id).where(Profile.user_id == user_id))
    if profile_id is None or _stored(db, profile_id, "steam").get("steam_id"):
        return False
    merge_credentials(db, profile_id, "steam", {"steam_id": steam_id})
    return True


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
    settings = get_settings()
    igdb = credentials_for(db, profile_id, "igdb")
    steam = credentials_for(db, profile_id, "steam")
    steam_id = steam.get("steam_id", "")
    return {
        "psn": psn_status(credentials_for(db, profile_id, "psn")),
        "gog": {**gog_status(credentials_for(db, profile_id, "gog")), "login_url": gog_login_url()},
        "nintendo": nintendo_status(credentials_for(db, profile_id, "nintendo")),
        "igdb": {
            "configured": bool(igdb.get("client_id") and igdb.get("client_secret")),
            "shared": bool(settings.igdb_client_id and settings.igdb_client_secret),
        },
        "steam": {
            "configured": bool(steam.get("api_key") and steam_id),
            "steam_id_hint": ("••••" + steam_id[-4:]) if steam_id else None,
            "shared_key": bool(settings.steam_api_key),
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
