import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import keyring
from keyring.backends import fail, null
from keyring.errors import PasswordDeleteError

from . import CliError

SERVICE = "gamestack-cli"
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
        with _keychain_errors():
            stored = keyring.get_password(SERVICE, self.origin)
        return json.loads(stored) if stored else None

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
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise CliError(f"Cannot read the token file {self.path}.") from exc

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
        return self._read().get(self.origin)

    def save(self, tokens: dict) -> None:
        self._write({**self._read(), self.origin: tokens})

    def delete(self) -> None:
        entries = self._read()
        if entries.pop(self.origin, None) is not None:
            self._write(entries)


def open_store(origin: str) -> KeychainStore | FileStore:
    path = os.environ.get(TOKEN_FILE_VARIABLE)
    return FileStore(origin, Path(path).expanduser()) if path else KeychainStore(origin)
