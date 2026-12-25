import json

import pytest
from fake_server import ORIGIN, game

from gamestack_cli.main import main
from gamestack_cli.store import open_store


def expire(**changes):
    store = open_store(ORIGIN)
    store.save({**store.load(), **changes})


def test_an_expiring_token_is_renewed_before_the_call(signed_in):
    expire(expires_at=0)

    assert main(["status", "--json"]) == 0

    assert signed_in.requests == ["/oauth/token", "/mcp"]
    assert open_store(ORIGIN).load()["refresh_token"] == "refresh-2"


def test_a_refused_token_is_renewed_once(signed_in):
    signed_in.valid_access = set()

    assert main(["status", "--json"]) == 0
    assert signed_in.requests == ["/mcp", "/oauth/token", "/mcp"]


def test_a_dead_refresh_token_asks_for_login(signed_in, capsys):
    expire(expires_at=0)
    signed_in.refresh_error = "invalid_grant"

    assert main(["status"]) == 1
    assert capsys.readouterr().err.strip() == "Your sign-in has expired. Run gamestack login."


def test_a_network_error_keeps_the_tokens(signed_in, capsys):
    expire(expires_at=0)
    signed_in.offline.add("/oauth/token")

    assert main(["status"]) == 1

    assert capsys.readouterr().err.strip() == f"Cannot reach {ORIGIN}."
    assert open_store(ORIGIN).load()["refresh_token"] == "refresh-1"


@pytest.mark.parametrize(
    ("query", "moved"),
    [("hades", [1]), ("42", [42]), ("celes", [3]), ("HADES II", [2])],
)
def test_a_name_finds_one_game(signed_in, capsys, query, moved):
    signed_in.games = [game(2, "Hades II"), game(1, "Hades"), game(3, "Celeste")]

    assert main(["next", "set", query, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["got"] == {"igdb_ids": moved}


def test_several_matches_are_listed_and_nothing_changes(signed_in, capsys):
    signed_in.games = [game(1, "Hades"), game(2, "Hades II"), game(4, "Shades")]

    assert main(["move", "ade", "playing"]) == 1

    err = capsys.readouterr().err
    assert all(line in err for line in ("1  Hades", "2  Hades II", "4  Shades"))
    assert signed_in.requests.count("/mcp") == 3


@pytest.mark.parametrize(("typed", "sent"), [("fin", "Finished"), ("PLAYING", "Playing"), ("pa", "Paused")])
def test_statuses_match_by_case_and_prefix(signed_in, capsys, typed, sent):
    assert main(["ls", "--status", typed, "--json"]) == 0

    assert main(["ls", "--status", "p"]) == 1
    assert "Playing, Paused" in capsys.readouterr().err


def test_server_text_cannot_drive_the_terminal(signed_in, capsys):
    signed_in.games = [game(1, "Ha\x1b[31mdes\u202e\x07\nnext")]

    assert main(["ls"]) == 0

    out = capsys.readouterr().out
    assert "Ha[31mdes next" in out
    assert not set("\x1b\x07\u202e") & set(out)


def test_wide_tables_fit_the_terminal(signed_in, capsys, monkeypatch):
    signed_in.games = [game(1, "A very long name " * 10)]
    monkeypatch.setenv("COLUMNS", "70")

    assert main(["ls"]) == 0
    assert max(map(len, capsys.readouterr().out.splitlines())) <= 70


@pytest.mark.parametrize(("arguments", "shown"), [([], 7), (["--limit", "5"], 5), (["--limit", "200"], 7)])
def test_ls_pages_until_it_has_what_was_asked_for(signed_in, capsys, arguments, shown):
    signed_in.games = [game(i, f"Game {i}") for i in range(1, 8)]

    assert main(["ls", "--json", *arguments]) == 0

    result = json.loads(capsys.readouterr().out)
    assert (result["total"], [g["igdb_id"] for g in result["games"]]) == (7, list(range(1, shown + 1)))


def test_whoami_names_the_person(signed_in, capsys):
    assert main(["whoami"]) == 0
    assert "Alex" in capsys.readouterr().out


def test_together_refuses_a_limit_the_server_refuses(server):
    with pytest.raises(SystemExit):
        main(["together", "--limit", "101"])


def test_usage_errors_exit_with_two(server):
    with pytest.raises(SystemExit) as stopped:
        main(["rate", "Hades", "9"])
    assert stopped.value.code == 2
