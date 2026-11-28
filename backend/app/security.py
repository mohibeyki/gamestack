from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from .config import get_settings


class CredentialError(RuntimeError):
    """The encryption key is missing/invalid or no longer matches the stored data. Message is safe to show."""


def _fernet() -> MultiFernet:
    """APP_ENCRYPTION_KEY is one Fernet key, or a comma-separated list: the first encrypts, every one decrypts."""
    raw = get_settings().app_encryption_key
    keys = [part.strip() for part in raw.split(",") if part.strip()]
    if not keys:
        raise CredentialError("APP_ENCRYPTION_KEY is not set on the server, so credentials cannot be stored or read")
    try:
        return MultiFernet([Fernet(key.encode()) for key in keys])
    except Exception as exc:
        raise CredentialError("APP_ENCRYPTION_KEY on the server is invalid") from exc


def validate_key() -> None:
    """Raise CredentialError if the configured key cannot be used."""
    _fernet()


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise CredentialError(
            "Stored credentials cannot be decrypted; APP_ENCRYPTION_KEY differs from the one used to save them"
        ) from exc


def rotate_secret(value: str) -> str:
    """The same secret encrypted with the first (newest) key."""
    try:
        return _fernet().rotate(value.encode()).decode()
    except InvalidToken as exc:
        raise CredentialError("A stored credential cannot be decrypted with any key in APP_ENCRYPTION_KEY") from exc
