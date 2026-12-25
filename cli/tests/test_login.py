import stat
import webbrowser

import httpx
import keyring
import pytest
from fake_server import ORIGIN
from keyring.backends import fail

from gamestack_cli import auth
from gamestack_cli.main import main
from gamestack_cli.store import open_store


def use_browser(monkeypatch, visit):
    pages = []
    monkeypatch.setattr(webbrowser, "open", lambda url: pages.append(visit(url)))
    return pages


def test_login_stores_tokens_and_ignores_stray_requests(server, monkeypatch, capsys):
    def visit(url):
        redirect = httpx.URL(url).params["redirect_uri"]
        assert redirect.startswith("http://127.0.0.1:") and redirect.endswith("/callback")
        assert httpx.get(redirect.replace("/callback", "/favicon.ico"), trust_env=False).status_code == 404
        assert server.browser(url, state="forged").status_code == 400
        return server.browser(url)

    pages = use_browser(monkeypatch, visit)

    assert main(["login"]) == 0

    out = capsys.readouterr().out
    assert f"Logged in as Alex to {ORIGIN} (read and change)." in out and f"{ORIGIN}/oauth/authorize?" in out
    assert "access-1" not in out and "refresh-1" not in out
    assert "You're signed in to Gamestack." in pages[0].text and "the-code" not in pages[0].text
    assert open_store(ORIGIN).load()["refresh_token"] == "refresh-1"


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ({"code": None, "error": "access_denied"}, "Sign-in was cancelled."),
        ({"iss": "https://evil.example"}, "The sign-in answer came from another server."),
        ({"iss": None}, "The sign-in answer came from another server."),
    ],
)
def test_login_refuses_bad_answers(server, monkeypatch, capsys, answer, message):
    use_browser(monkeypatch, lambda url: server.browser(url, **answer))

    assert main(["login"]) == 1

    assert capsys.readouterr().err.strip() == message
    assert "/oauth/token" not in server.requests
    assert open_store(ORIGIN).load() is None


def test_login_without_a_name_still_says_where(server, monkeypatch, capsys):
    server.person = None
    use_browser(monkeypatch, server.browser)

    assert main(["login"]) == 0
    assert f"Logged in to {ORIGIN} (read and change)." in capsys.readouterr().out


def test_login_times_out(server, monkeypatch, capsys):
    monkeypatch.setattr(auth, "LOGIN_SECONDS", 0.05)
    use_browser(monkeypatch, lambda url: None)

    assert main(["login"]) == 1
    assert "timed out" in capsys.readouterr().err


@pytest.mark.parametrize("key", ["authorization_endpoint", "token_endpoint", "revocation_endpoint", "issuer"])
def test_login_stays_on_the_server_origin(server, monkeypatch, capsys, key):
    server.metadata[key] = "https://evil.example/oauth/token"
    use_browser(monkeypatch, pytest.fail)

    assert main(["login"]) == 1
    assert open_store(ORIGIN).load() is None


def test_plain_http_is_refused_off_this_computer(server, capsys):
    assert main(["login", "--server", "http://games.example"]) == 1
    assert "https" in capsys.readouterr().err
    assert server.requests == []


def test_without_a_keychain_login_names_the_token_file(server, monkeypatch, capsys):
    keyring.set_keyring(fail.Keyring())
    use_browser(monkeypatch, pytest.fail)

    assert main(["login"]) == 1
    assert "GAMESTACK_TOKEN_FILE" in capsys.readouterr().err


def test_the_token_file_is_private(server, monkeypatch, tmp_path, memory_keyring):
    path = tmp_path / "tokens.json"
    monkeypatch.setenv("GAMESTACK_TOKEN_FILE", str(path))
    use_browser(monkeypatch, server.browser)

    assert main(["login"]) == 0

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert memory_keyring.passwords == {}
    assert main(["logout"]) == 0
    assert open_store(ORIGIN).load() is None and server.revoked == ["refresh-1"]


def test_logout_deletes_the_tokens_even_offline(signed_in, capsys):
    signed_in.offline.add("/oauth/revoke")

    assert main(["logout"]) == 0

    assert "could not be reached" in capsys.readouterr().out
    assert open_store(ORIGIN).load() is None
