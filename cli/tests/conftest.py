import time

import httpx
import keyring
import pytest
from fake_server import ORIGIN, FakeServer
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError

from gamestack_cli import client
from gamestack_cli.store import open_store


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.passwords = {}

    def get_password(self, service, username):
        return self.passwords.get((service, username))

    def set_password(self, service, username, password):
        self.passwords[service, username] = password

    def delete_password(self, service, username):
        if self.passwords.pop((service, username), None) is None:
            raise PasswordDeleteError


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch, tmp_path):
    previous = keyring.get_keyring()
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for name in ("GAMESTACK_SERVER", "GAMESTACK_TOKEN_FILE", "COLUMNS", "NO_COLOR"):
        monkeypatch.delenv(name, raising=False)
    yield backend
    keyring.set_keyring(previous)


@pytest.fixture
def server(monkeypatch):
    fake = FakeServer()
    monkeypatch.setattr(
        client, "new_http_client", lambda origin, loopback: httpx.Client(transport=fake.transport(), timeout=5)
    )
    monkeypatch.setenv("GAMESTACK_SERVER", ORIGIN)
    return fake


@pytest.fixture
def signed_in(server, memory_keyring):
    open_store(ORIGIN).save(
        {
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "expires_at": time.time() + 3600,
            "scope": "gamestack:read gamestack:write",
            "token_endpoint": f"{ORIGIN}/oauth/token",
            "revocation_endpoint": f"{ORIGIN}/oauth/revoke",
            "resource": f"{ORIGIN}/mcp",
        }
    )
    server.issued = 1
    return server
