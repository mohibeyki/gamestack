import hashlib
import json
from typing import Any

from sqlalchemy import text

from .database import SessionLocal
from .security import decrypt_secret, encrypt_secret

_SECONDS_LEFT = "extract(epoch FROM expires_at - now())"


def key_for(kind: str, secret: str) -> str:
    return f"{kind}:{hashlib.sha256(secret.encode()).hexdigest()}"


def _execute(sql: str, **params: Any):
    with SessionLocal() as db:
        result = db.execute(text(sql), params)
        row = result.first() if result.returns_rows else None
        db.commit()
    return row


_EXPIRY = "now() + make_interval(secs => :ttl)"


def put(key: str, value: Any, ttl_seconds: float) -> None:
    _execute(
        f"""INSERT INTO ephemeral_state (key, value, hits, expires_at) VALUES (:key, :value, 0, {_EXPIRY})
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, hits = 0, expires_at = EXCLUDED.expires_at""",
        key=key,
        value=encrypt_secret(json.dumps(value)),
        ttl=ttl_seconds,
    )


def take(key: str) -> Any | None:
    row = _execute("DELETE FROM ephemeral_state WHERE key = :key AND expires_at > now() RETURNING value", key=key)
    return json.loads(decrypt_secret(row[0])) if row and row[0] is not None else None


def peek(key: str) -> tuple[Any, float] | None:
    """The value and the seconds it still lives, without using it up."""
    row = _execute(
        f"SELECT value, {_SECONDS_LEFT} FROM ephemeral_state WHERE key = :key AND expires_at > now()", key=key
    )
    return (json.loads(decrypt_secret(row[0])), float(row[1])) if row and row[0] is not None else None


def add_once(key: str, ttl_seconds: float) -> bool:
    """False when the key is already there and not expired."""
    row = _execute(
        f"""INSERT INTO ephemeral_state (key, value, hits, expires_at) VALUES (:key, NULL, 0, {_EXPIRY})
        ON CONFLICT (key) DO UPDATE SET expires_at = EXCLUDED.expires_at, hits = 0
        WHERE ephemeral_state.expires_at <= now() RETURNING key""",
        key=key,
        ttl=ttl_seconds,
    )
    return row is not None


def incr(key: str, ttl_seconds: float) -> int:
    """Count one more hit on the key (it starts at 1 and lives `ttl_seconds`); returns the new count."""
    row = _execute(
        f"""INSERT INTO ephemeral_state (key, value, hits, expires_at) VALUES (:key, NULL, 1, {_EXPIRY})
        ON CONFLICT (key) DO UPDATE SET hits = ephemeral_state.hits + 1 RETURNING hits""",
        key=key,
        ttl=ttl_seconds,
    )
    return int(row[0])


def delete_prefix(prefix: str) -> None:
    _execute("DELETE FROM ephemeral_state WHERE key LIKE :pattern", pattern=f"{prefix}%")


def purge() -> None:
    _execute("DELETE FROM ephemeral_state WHERE expires_at <= now()")
