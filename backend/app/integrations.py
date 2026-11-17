import json
from typing import Any

from sqlalchemy.orm import Session

from .config import get_settings
from .models import IntegrationCredential
from .security import decrypt_secret, encrypt_secret

PLATFORMS = {"igdb", "steam"}


def _stored(db: Session, user_id: int, platform: str) -> dict[str, str]:
    row = db.get(IntegrationCredential, (user_id, platform))
    return json.loads(decrypt_secret(row.encrypted_payload)) if row else {}


def credentials_for(db: Session, user_id: int, platform: str) -> dict[str, str]:
    """A user's own credentials, falling back to the instance-wide ones from the environment.

    The IGDB app credentials and the Steam Web API key can be shared by everyone on the instance.
    A SteamID identifies a person, so the environment value is only used in single-user mode.
    """
    settings = get_settings()
    stored = _stored(db, user_id, platform)
    if platform == "igdb":
        return {
            "client_id": stored.get("client_id") or settings.igdb_client_id,
            "client_secret": stored.get("client_secret") or settings.igdb_client_secret,
        }
    if platform == "steam":
        return {
            "api_key": stored.get("api_key") or settings.steam_api_key,
            "steam_id": stored.get("steam_id") or ("" if settings.multi_user else settings.steam_id),
        }
    raise ValueError("Unknown integration")


def save_credentials(db: Session, user_id: int, platform: str, values: dict[str, str]) -> None:
    if platform not in PLATFORMS:
        raise ValueError("Unknown integration")
    row = db.get(IntegrationCredential, (user_id, platform))
    payload = encrypt_secret(json.dumps(values))
    if row:
        row.encrypted_payload = payload
    else:
        db.add(IntegrationCredential(user_id=user_id, platform=platform, encrypted_payload=payload))
    db.commit()


def integration_status(db: Session, user_id: int) -> dict[str, dict[str, Any]]:
    settings = get_settings()
    igdb = credentials_for(db, user_id, "igdb")
    steam = credentials_for(db, user_id, "steam")
    steam_id = steam.get("steam_id", "")
    return {
        "igdb": {
            "configured": bool(igdb.get("client_id") and igdb.get("client_secret")),
            "shared": bool(settings.igdb_client_id and settings.igdb_client_secret),
        },
        "steam": {
            "configured": bool(steam.get("api_key") and steam_id),
            "steam_id_hint": ("••••" + steam_id[-4:]) if steam_id else None,
            "shared_key": bool(settings.steam_api_key),
        },
    }
