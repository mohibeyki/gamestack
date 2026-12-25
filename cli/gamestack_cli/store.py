import json
import os
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import keyring
from keyring.backends import fail, null
from keyring.errors import PasswordDeleteError

from . import CliError

SERVICE = "gamestack-cli"
READ_RETRY_SECONDS = 0.1
TOKEN_TEXTS = ("access_token", "refresh_token", "token_endpoint", "revocation_endpoint", "resource")
TOKEN_FILE_VARIABLE = "GAMESTACK_TOKEN_FILE"
NO_KEYCHAIN = f"No system keychain is available. Set {TOKEN_FILE_VARIABLE} to a file path to store the sign-in there."


@contextmanager
def _keychain_errors() -> Iterator[None]:
    try:
        yield
    except PasswordDeleteError:
        raise
    except Exception as exc:
        raise CliError(f"The system keychain failed ({type(exc).__name__}).") from exc


def _tokens(value: object) -> dict | None:
    complete = isinstance(value, dict) and all(isinstance(value.get(key), str) for key in TOKEN_TEXTS)
    return value if complete and isinstance(value.get("expires_at"), (int, float)) else None


class KeychainStore:
    def __init__(self, origin: str):
        self.origin = origin

    def _available(self) -> bool:
        return not isinstance(keyring.get_keyring(), (fail.Keyring, null.Keyring))

    def require_usable(self) -> None:
        if not self._available():
            raise CliError(NO_KEYCHAIN)
        self.load()

    def load(self) -> dict | None:
        if not self._available():
            return None
        stored = self._read()
        if stored is None:
            time.sleep(READ_RETRY_SECONDS)
            stored = self._read()
        try:
            return _tokens(json.loads(stored)) if stored else None
        except ValueError:
            return None

    def _read(self) -> str | None:
        with _keychain_errors():
            return keyring.get_password(SERVICE, self.origin)

    def save(self, tokens: dict) -> None:
        if not self._available():
            raise CliError(NO_KEYCHAIN)
        with _keychain_errors():
            keyring.set_password(SERVICE, self.origin, json.dumps(tokens))

    def delete(self) -> None:
        try:
            with _keychain_errors():
                keyring.delete_password(SERVICE, self.origin)
        except PasswordDeleteError:
            pass


class FileStore:
    def __init__(self, origin: str, path: Path):
        self.origin = origin
        self.path = path

    def _read(self) -> dict:
        unreadable = f"Cannot read the token file {self.path}. Delete it or use another path."
        try:
            text = self.path.read_text(encoding="utf-8")
            entries = json.loads(text) if text.strip() else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise CliError(unreadable) from exc
        if not isinstance(entries, dict):
            raise CliError(unreadable)
        return entries

    def _write(self, entries: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".gamestack-")
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(entries, file)
            os.replace(temporary, self.path)
        except OSError as exc:
            raise CliError(f"Cannot write the token file {self.path}.") from exc

    def require_usable(self) -> None:
        self._write(self._read())

    def load(self) -> dict | None:
        return _tokens(self._read().get(self.origin))

    def save(self, tokens: dict) -> None:
        self._write({**self._read(), self.origin: tokens})

    def delete(self) -> None:
        entries = self._read()
        if entries.pop(self.origin, None) is not None:
            self._write(entries)


def open_store(origin: str) -> KeychainStore | FileStore:
    path = os.environ.get(TOKEN_FILE_VARIABLE)
    return FileStore(origin, Path(path).expanduser()) if path else KeychainStore(origin)
