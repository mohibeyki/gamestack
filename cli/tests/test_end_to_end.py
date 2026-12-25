import json
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import httpx
import pytest

from gamestack_cli.main import main

SERVE = Path(__file__).with_name("serve_backend.py")
START_SECONDS = 60


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="module")
def backend():
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, str(SERVE), str(port)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        session = process.stdout.readline().strip()
        assert session, "the backend did not start"
        deadline = time.monotonic() + START_SECONDS
        while True:
            try:
                httpx.get(origin + "/.well-known/oauth-protected-resource/mcp", trust_env=False)
                break
            except httpx.ConnectError:
                assert time.monotonic() < deadline, "the backend did not answer"
                time.sleep(0.05)
        yield origin, session
    finally:
        process.stdin.close()
        process.wait(timeout=30)


def approve_in_browser(origin: str, session: str):
    def visit(url: str) -> None:
        with httpx.Client(trust_env=False) as browser:
            location = browser.get(url).headers["location"]
            request_id = location.removeprefix("/connect/")
            decision = browser.post(
                f"{origin}/api/v1/connect/{request_id}",
                json={"approve": True, "access": "write"},
                headers={"Authorization": f"Bearer {session}"},
            )
            assert browser.get(decision.json()["redirect_to"]).status_code == 200

    return visit


def test_sign_in_and_use_the_library(backend, monkeypatch, capsys):
    origin, session = backend
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.setattr(webbrowser, "open", approve_in_browser(origin, session))

    def run(*arguments):
        code = main([*arguments, "--server", origin])
        captured = capsys.readouterr()
        assert code == 0, captured.err
        return captured.out

    assert f"Logged in as Alex to {origin} (read and change)." in run("login")
    assert "Alex" in run("whoami")
    assert "4 games" in run("status")
    assert "Celeste" in run("ls")
    backlog = run("ls", "--backlog")
    assert "Celeste" in backlog and "Hades II" not in backlog
    run("next", "add", "Celeste")
    run("next", "add", "tunic", "--first")
    assert run("next").index("Tunic") < run("next").index("Celeste")
    assert "Chapter 7" in run("show", "celeste")
    assert "Celeste" not in run("next", "remove", "celeste")
    assert "Up Next is empty." in run("next", "clear")
    assert main(["show", "999", "--server", origin]) == 1
    assert "Use gamestack ls to find ids." in capsys.readouterr().err
    assert "Moved Tunic to Playing." in run("move", "tunic", "playi")
    assert "Rated Tunic 4/5." in run("rate", "tunic", "4")
    assert "Saved the note for Tunic." in run("note", "tunic", "Find", "the", "manual")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "1")
    assert "Added Outer Wilds to Owned." in run("add", "outer", "wilds", "--status", "own")
    assert "Hades II" in run("upcoming")
    assert "Sam: owned" in run("together", "sam")
    assert json.loads(run("show", "14", "--json"))["notes"] == "Find the manual"

    run("logout")
    assert main(["status", "--server", origin]) == 1
    assert "gamestack login" in capsys.readouterr().err

    run("login", "--read-only")
    assert main(["rate", "14", "5", "--server", origin]) == 1
    refusal = capsys.readouterr().err
    assert "read-only" in refusal and "Run gamestack login to allow changes." in refusal
