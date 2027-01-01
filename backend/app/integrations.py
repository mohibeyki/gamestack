import json
from datetime import datetime, timezone
from functools import partial
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import IntegrationCredential, Profile, SteamAccount, utcnow
from .security import decrypt_secret, encrypt_secret
from .util import column_length, parse_time

PLATFORMS = {"steam", "psn", "gog", "nintendo", "xbox"}


GOG_CLIENT_ID = "46899977096215655"


def gog_redirect_uri() -> str:
    return f"{get_settings().gog_embed_url}/on_login_success?origin=client"


def gog_login_url() -> str:
    redirect = quote(gog_redirect_uri(), safe="")
    return (
        f"{get_settings().gog_auth_url}/auth?client_id={GOG_CLIENT_ID}&redirect_uri={redirect}"
        "&response_type=code&layout=client2"
    )


def _stored(db: Session, profile_id: int, platform: str) -> dict[str, str]:
    row = db.get(IntegrationCredential, (profile_id, platform))
    return json.loads(decrypt_secret(row.encrypted_payload)) if row else {}


def locked_credentials(db: Session, profile_id: int, platform: str) -> dict[str, str]:
    row = db.scalar(
        select(IntegrationCredential)
        .where(IntegrationCredential.profile_id == profile_id, IntegrationCredential.platform == platform)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return json.loads(decrypt_secret(row.encrypted_payload)) if row else {}


def linked_steam_id(db: Session, profile_id: int) -> str | None:
    return db.scalar(
        select(SteamAccount.steam_id)
        .join(Profile, Profile.user_id == SteamAccount.user_id)
        .where(Profile.id == profile_id)
    )


def credentials_for(db: Session, profile_id: int, platform: str) -> dict[str, str]:
    stored = _stored(db, profile_id, platform)
    if platform == "steam":
        user_id = profile_user_id(db, profile_id)
        steam_id = linked_steam_id(db, profile_id) if user_id is not None else stored.get("steam_id")
        return {
            "api_key": get_settings().steam_api_key,
            "steam_id": steam_id or "",
            "import_wishlist": stored.get("import_wishlist", True) is not False,
        }
    if platform in ("psn", "gog", "nintendo", "xbox"):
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

    renewable = bool(creds.get("npsso"))
    needs_reconnect = bool(creds.get("refresh_token")) and (
        bool(creds.get("needs_reconnect")) or not (configured or renewable)
    )
    configured = bool(creds.get("refresh_token")) and (configured or renewable) and not needs_reconnect
    return {
        "configured": configured,
        "online_id": creds.get("online_id") or None,
        "expires_at": expires_out if configured and not renewable else None,
        "needs_reconnect": needs_reconnect,
    }


def token_status(creds: dict[str, Any], token_key: str, name_key: str) -> dict[str, Any]:
    has_token = bool(creds.get(token_key))
    needs_reconnect = has_token and bool(creds.get("needs_reconnect"))
    return {
        "configured": has_token and not needs_reconnect,
        name_key: creds.get(name_key) or None,
        "needs_reconnect": needs_reconnect,
    }


gog_status = partial(token_status, token_key="refresh_token", name_key="username")
nintendo_status = partial(token_status, token_key="session_token", name_key="nickname")


def xbox_status(creds: dict[str, Any]) -> dict[str, Any]:
    from . import xbox

    status = token_status(creds, "refresh_token", "gamertag")
    return {**status, "configured": status["configured"] and xbox.is_configured()}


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
) -> bool:
    owner = db.scalar(select(model.user_id).where(getattr(model, key_column) == key))
    if owner is not None and owner != user_id:
        raise taken
    row = db.scalar(select(model).where(model.user_id == user_id))
    replaced = row is not None and getattr(row, key_column) != key
    if row is None:
        row = model(user_id=user_id, **{key_column: key})
        db.add(row)
    elif replaced:
        setattr(row, key_column, key)
        row.linked_at = utcnow()
    for name, value in fields.items():
        setattr(row, name, value[: column_length(getattr(model, name))] if isinstance(value, str) else value)
    db.flush()
    return replaced


def profile_user_id(db: Session, profile_id: int) -> int | None:
    return db.scalar(select(Profile.user_id).where(Profile.id == profile_id))
