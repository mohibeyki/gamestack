from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings


class CredentialError(RuntimeError):
    """The encryption key is missing/invalid or no longer matches the stored data. Message is safe to show."""


def _fernet() -> Fernet:
    key = get_settings().app_encryption_key
    if not key:
        raise CredentialError("APP_ENCRYPTION_KEY is not set on the server, so credentials cannot be stored or read")
    try:
        return Fernet(key.encode())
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
