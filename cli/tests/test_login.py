import json
import socket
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
    assert "window.close()" in pages[0].text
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
    pages = use_browser(monkeypatch, lambda url: server.browser(url, **answer))

    assert main(["login"]) == 1

    assert "window.close()" not in pages[0].text
    assert capsys.readouterr().err.strip() == message
    assert "/oauth/token" not in server.requests
    assert open_store(ORIGIN).load() is None


def test_login_without_a_name_still_says_where(server, monkeypatch, capsys):
    server.person = None
    use_browser(monkeypatch, server.browser)

    assert main(["login"]) == 0
    assert f"Logged in to {ORIGIN} (read and change)." in capsys.readouterr().out


def test_an_unwritable_config_folder_still_signs_in_and_revokes_the_old_sign_in(
    signed_in, monkeypatch, capsys, tmp_path
):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "file"))
    use_browser(monkeypatch, signed_in.browser)

    assert main(["login"]) == 0

    captured = capsys.readouterr()
    assert "Logged in as Alex" in captured.out and "Could not save the server address" in captured.err
    assert signed_in.revoked == ["refresh-1"]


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

    assert "did not confirm" in capsys.readouterr().out
    assert open_store(ORIGIN).load() is None


def test_a_sign_in_that_cannot_be_saved_is_revoked(server, monkeypatch, capsys, memory_keyring):
    def refuse(*_):
        raise OSError

    monkeypatch.setattr(memory_keyring, "set_password", refuse)
    pages = use_browser(monkeypatch, server.browser)

    assert main(["login"]) == 1

    assert "Sign-in failed." in pages[0].text and "window.close()" not in pages[0].text
    assert server.revoked == ["refresh-1"]
    assert "keychain failed" in capsys.readouterr().err


@pytest.mark.parametrize("damaged", ["not json", "[]", '{"access_token": "only"}'])
def test_a_damaged_keychain_entry_is_replaced_at_login(server, monkeypatch, memory_keyring, damaged):
    memory_keyring.passwords["gamestack-cli", ORIGIN] = damaged
    use_browser(monkeypatch, server.browser)

    assert open_store(ORIGIN).load() is None
    assert main(["login"]) == 0
    assert open_store(ORIGIN).load()["refresh_token"] == "refresh-1"


@pytest.mark.parametrize("damaged", ["", json.dumps({ORIGIN: "nonsense"})])
def test_an_empty_or_damaged_token_file_is_replaced_at_login(server, monkeypatch, tmp_path, damaged):
    path = tmp_path / "tokens.json"
    path.write_text(damaged)
    monkeypatch.setenv("GAMESTACK_TOKEN_FILE", str(path))
    use_browser(monkeypatch, server.browser)

    assert main(["login"]) == 0
    assert open_store(ORIGIN).load()["refresh_token"] == "refresh-1"


@pytest.mark.parametrize("content", ["not json", "[]"])
def test_a_file_that_is_not_a_token_file_is_left_alone(server, monkeypatch, tmp_path, capsys, content):
    path = tmp_path / "tokens.json"
    path.write_text(content)
    monkeypatch.setenv("GAMESTACK_TOKEN_FILE", str(path))
    use_browser(monkeypatch, pytest.fail)

    assert main(["login"]) == 1
    assert "Cannot read the token file" in capsys.readouterr().err and path.read_text() == content


def test_a_read_during_another_process_save_is_tried_again(signed_in, monkeypatch, memory_keyring):
    answers = [None]
    read = memory_keyring.get_password
    monkeypatch.setattr(memory_keyring, "get_password", lambda *key: answers.pop() if answers else read(*key))

    assert main(["status", "--json"]) == 0


def test_a_save_another_process_won_does_not_fail_the_command(signed_in, monkeypatch, memory_keyring):
    store = open_store(ORIGIN)
    store.save({**store.load(), "expires_at": 0})
    write = memory_keyring.set_password

    def lose_the_race(service, username, password):
        write(service, username, password.replace("refresh-2", "refresh-other"))
        raise OSError

    monkeypatch.setattr(memory_keyring, "set_password", lose_the_race)

    assert main(["status", "--json"]) == 0


@pytest.mark.parametrize("suffix", ["\x1b]0;x\x07", "#part"])
def test_login_refuses_unsafe_addresses(server, monkeypatch, capsys, suffix):
    server.metadata["authorization_endpoint"] += suffix
    use_browser(monkeypatch, pytest.fail)

    assert main(["login"]) == 1

    captured = capsys.readouterr()
    assert "not safe" in captured.err and "\x1b" not in captured.out + captured.err


@pytest.mark.parametrize(
    ("status", "message"), [(429, "Too many requests."), (500, "The server has a problem (status 500).")]
)
def test_login_names_a_busy_or_broken_server(server, monkeypatch, capsys, status, message):
    monkeypatch.setattr(server, "handle", lambda request: httpx.Response(status))

    assert main(["login"]) == 1
    assert capsys.readouterr().err.startswith(message)


def test_login_refuses_settings_of_the_wrong_type(server, capsys):
    server.metadata["code_challenge_methods_supported"] = None

    assert main(["login"]) == 1
    assert "not safe to use" in capsys.readouterr().err


def test_login_can_use_a_chosen_port(server, monkeypatch, capsys):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    seen = []

    def visit(url):
        seen.append(httpx.URL(url).params["redirect_uri"])
        return server.browser(url)

    use_browser(monkeypatch, visit)

    assert main(["login", "--port", str(port)]) == 0
    assert seen == [f"http://127.0.0.1:{port}/callback"]

    with socket.create_server(("127.0.0.1", port)):
        assert main(["login", "--port", str(port)]) == 1
    assert f"Cannot use port {port}." in capsys.readouterr().err
