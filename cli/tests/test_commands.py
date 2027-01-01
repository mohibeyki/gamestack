import json
import sys

import httpx
import pytest
from fake_server import ORIGIN, game

from gamestack_cli import output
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


def moved(server):
    return [arguments["igdb_ids"] for name, arguments in server.calls if name == "move_games"]


def tools_called(server):
    return [name for name, _ in server.calls]


@pytest.mark.parametrize(
    ("typed", "found"),
    [
        (["hades"], 1),
        (["42"], 42),
        (["celes"], 3),
        (["HADES", "II"], 2),
        (["half", "life"], 4),
        (["nier", "automata"], 5),
        (["assassins"], 6),
        (["portal", "2"], 7),
        (["life", "is"], 8),
        (["mata"], 5),
    ],
)
def test_all_words_before_the_status_name_one_game(signed_in, typed, found):
    signed_in.games = [
        game(1, "Hades"),
        game(2, "Portal and Thief II"),
        game(3, "Celeste"),
        game(4, "Half-Life"),
        game(5, "NieR: Automata"),
        game(6, "Assassin\u2019s Creed"),
        game(7, "Portal 2"),
        game(8, "Life is Strange"),
    ]
    if found == 2:
        signed_in.games[1] = game(2, "Hades II")

    assert main(["move", *typed, "playing"]) == 0

    assert moved(signed_in) == [[found]]


@pytest.mark.parametrize("command", [["move", "hades", "celeste", "playing"], ["move", "nope", "playing"]])
def test_no_command_takes_two_games(signed_in, capsys, command):
    signed_in.games = [game(1, "Hades"), game(3, "Celeste")]

    assert main(command) == 1

    assert "No game in your library matches" in capsys.readouterr().err
    assert moved(signed_in) == []


@pytest.mark.parametrize(
    ("typed", "listed"), [("had", ["Hades", "Hades II"]), ("ades", ["Hades", "Hades II", "Shades"])]
)
def test_several_matches_are_listed_and_nothing_changes(signed_in, capsys, typed, listed):
    signed_in.games = [game(1, "Hades"), game(2, "Hades II"), game(4, "Shades")]

    assert main(["move", typed, "playing"]) == 1

    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == f"Several games match '{typed}'. Use an id."
    assert [line.split("  ")[-1] for line in lines[1:]] == listed
    assert moved(signed_in) == []


@pytest.mark.parametrize(
    "typed",
    [
        ["hades", "ii", "so", "good"],
        ["final", "fantasy", "was", "fine"],
        ["witcher", "3", "great"],
        ["hades", "i", "love", "it"],
    ],
)
def test_a_note_never_goes_to_a_shorter_name(signed_in, capsys, typed):
    names = ["Hades", "Hades II", "Final", "Final Fantasy", "Witcher", "The Witcher 3"]
    signed_in.games = [game(number, name) for number, name in enumerate(names, 1)]

    assert main(["note", *typed]) == 1

    assert "Put quotes around the name and the text" in capsys.readouterr().err
    assert "update_game" not in tools_called(signed_in)


@pytest.mark.parametrize("text", ["i love it", "!!!", ""])
def test_a_quoted_note_is_saved(signed_in, text):
    signed_in.games = [game(1, "Hades"), game(2, "Hades II")]

    assert main(["note", "hades", text]) == 0

    assert signed_in.calls[-1][1]["igdb_id"] == 1


@pytest.mark.parametrize(
    ("typed", "sent"),
    [
        (["show", "hades", "ii"], {"igdb_id": 2}),
        (["rate", "hades", "ii", "5"], {"igdb_id": 2, "my_rating": 5}),
    ],
)
def test_one_game_takes_unquoted_words(signed_in, typed, sent):
    signed_in.games = [game(1, "Hades"), game(2, "Hades II")]

    assert main([*typed, "--json"] if typed[0] == "show" else typed) == 0

    assert signed_in.calls[-1][1] == sent


def test_a_number_that_is_a_name_and_an_id_lists_both(signed_in, capsys):
    signed_in.games = [game(21, "1942"), game(1942, "The Witcher 3")]

    assert main(["move", "1942", "playing"]) == 1

    err = capsys.readouterr().err
    assert "21  1942" in err and "1942  The Witcher 3" in err
    assert moved(signed_in) == []


@pytest.mark.parametrize(
    ("typed", "found"),
    [("1942", 21), ("99", 99), ("2", 2), ("2077", 2077)],
)
def test_a_number_is_a_name_then_an_id_then_part_of_a_name(signed_in, typed, found):
    signed_in.games = [game(21, "1942"), game(2, "Celeste"), game(7, "Portal 2"), game(8, "Cyberpunk 2077")]

    assert main(["move", typed, "playing"]) == 0

    assert moved(signed_in) == [[found]]


@pytest.mark.parametrize(
    ("before", "typed", "after"),
    [
        ([1], ["add", "hades", "ii"], [1, 2]),
        ([1], ["add", "hades", "ii", "--first"], [2, 1]),
        ([1, 2], ["add", "hades", "ii"], [1, 2]),
        ([1, 2], ["add", "hades", "ii", "--first"], [2, 1]),
        ([1, 2, 3, 4, 5], ["add", "5", "--first"], [5, 1, 2, 3, 4]),
        ([1, 2], ["remove", "hades"], [2]),
    ],
)
def test_next_changes_one_game(signed_in, before, typed, after):
    signed_in.games = [game(1, "Hades"), game(2, "Hades II")]
    signed_in.up_next = before

    assert main(["next", *typed]) == 0

    assert signed_in.up_next == after


@pytest.mark.parametrize(
    ("typed", "message"),
    [(["add", "9"], "Up Next is full (5 games)"), (["remove", "9"], "is not in Up Next")],
)
def test_next_refuses_what_it_cannot_do(signed_in, capsys, typed, message):
    signed_in.up_next = [1, 2, 3, 4, 5]

    assert main(["next", *typed]) == 1

    assert message in capsys.readouterr().err
    assert "set_up_next" not in tools_called(signed_in)


def test_long_candidate_lists_are_cut(signed_in, capsys):
    signed_in.games = [game(number, f"Game {number}") for number in range(1, 15)]

    assert main(["show", "game"]) == 1

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 12 and lines[-1].strip() == "and 4 more"


@pytest.mark.parametrize(
    ("arguments", "shown", "note"),
    [
        ([], 50, "Showing 50 of 60 games. Use --all to see every game."),
        (["--all"], 60, None),
        (["--limit", "300"], 60, None),
    ],
)
def test_ls_shows_a_screenful_and_says_what_it_left_out(signed_in, capsys, arguments, shown, note):
    signed_in.games = [game(number, f"Game {number}") for number in range(1, 61)]

    assert main(["ls", *arguments]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert sum("Owned" in line for line in lines) == shown
    assert [line for line in lines if line.startswith("Showing")] == ([note] if note else [])


@pytest.mark.parametrize(("arguments", "shown"), [(["--json"], 60), (["--json", "--limit", "3"], 3)])
def test_ls_json_is_complete_unless_limited(signed_in, capsys, arguments, shown):
    signed_in.games = [game(number, f"Game {number}") for number in range(1, 61)]

    assert main(["ls", *arguments]) == 0

    assert len(json.loads(capsys.readouterr().out)["games"]) == shown


def test_together_says_when_games_are_left_out(signed_in, capsys):
    row = {"igdb_id": 1, "title": "Hades", "reason": "Both own it", "people": []}
    signed_in.shared = {"total": 30, "games": [row]}

    assert main(["together"]) == 0

    assert "Showing 1 of 30 games. Use --limit to see more." in capsys.readouterr().out


def test_suggest_shows_why_each_game_was_chosen(signed_in, capsys):
    signed_in.suggested = [{"igdb_id": 7, "name": "Celeste", "label": "Short one", "reason": "About 8 h to beat."}]

    assert main(["suggest"]) == 0

    out = capsys.readouterr().out
    assert all(text in out for text in ("WHY", "REASON", "Celeste", "Short one", "About 8 h to beat."))


def test_suggest_sends_the_time_the_store_and_the_set(signed_in, capsys):
    assert main(["suggest", "--hours", "5", "--store", "PSN", "--more", "2"]) == 0

    name, arguments = signed_in.calls[0]
    assert name == "play_next"
    assert (arguments["max_hours"], arguments["store"], arguments["round"]) == (5, "psn", 2)
    assert "Nothing to suggest." in capsys.readouterr().out


def test_next_clear_empties_up_next(signed_in):
    assert main(["next", "clear", "--json"]) == 0

    assert signed_in.calls == [("set_up_next", {"igdb_ids": []})]


@pytest.mark.parametrize(
    ("server_says", "shown"),
    [
        (
            "This app has read-only access. Connect it again.",
            "This app has read-only access. Connect it again. Run gamestack login to allow changes.",
        ),
        ("Not in your library: igdb_id 7. Use list_games to find ids.", "Use gamestack ls to find ids."),
    ],
)
def test_refusals_speak_about_the_command_line(signed_in, capsys, server_says, shown):
    signed_in.tool_error = ("update_game", server_says)

    assert main(["rate", "7", "5"]) == 1

    assert capsys.readouterr().err.strip().endswith(shown)


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (httpx.ReadTimeout("slow"), f"{ORIGIN} did not answer in time. A change may have been saved."),
        (httpx.ConnectTimeout("slow"), f"Cannot reach {ORIGIN}."),
        (httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED]"), f"The certificate of {ORIGIN} is not valid."),
    ],
)
def test_network_failures_say_what_happened(signed_in, capsys, monkeypatch, failure, message):
    def fail(request):
        raise failure

    monkeypatch.setattr(signed_in, "handle", fail)

    assert main(["status"]) == 1

    assert capsys.readouterr().err.startswith(message)


@pytest.mark.parametrize("result", [{}, {"structuredContent": None}, []])
def test_an_answer_without_data_is_not_from_gamestack(signed_in, capsys, monkeypatch, result):
    answer = httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})
    monkeypatch.setattr(signed_in, "handle", lambda request: answer)

    assert main(["status"]) == 1

    assert "not from Gamestack" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "environment", "message"),
    [
        (["status", "--server", "[bad"], {}, "'[bad' is not a server address."),
        (["status"], {"ALL_PROXY": "bogus://proxy"}, "Cannot use your proxy settings."),
    ],
)
def test_bad_settings_are_named(monkeypatch, capsys, arguments, environment, message):
    monkeypatch.setenv("GAMESTACK_SERVER", ORIGIN)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    assert main(arguments) == 1

    assert capsys.readouterr().err.startswith(message)


def test_hours_must_be_a_number(server):
    with pytest.raises(SystemExit) as stopped:
        main(["ls", "--max-hours", "nan"])
    assert stopped.value.code == 2


def test_wide_characters_wrap_at_the_terminal_width(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "20")

    output.paragraph("\u65e5" * 25 + " and  some words\n  kept  as is")

    lines = capsys.readouterr().out.splitlines()
    assert max(map(output.display_width, lines)) <= 20
    assert "".join(lines).count("\u65e5") == 25 and lines[-1] == "  kept  as is"


def test_narrow_tables_drop_columns_instead_of_wrapping(signed_in, capsys, monkeypatch):
    signed_in.games = [game(1, "A very long name " * 3)]
    monkeypatch.setenv("COLUMNS", "30")

    assert main(["ls"]) == 0

    out = capsys.readouterr().out
    assert max(map(len, out.splitlines())) <= 30 and "NAME" in out and "STORES" not in out


def test_add_lines_up_the_numbers(signed_in, capsys, monkeypatch):
    found = [
        {"igdb_id": number, "name": "Outer\x07 Wilds", "release_year": None, "status": None, "hidden": False}
        for number in range(1, 11)
    ]
    handle = signed_in.handle

    def search(request):
        if request.headers.get("mcp-name") != "search_igdb":
            return handle(request)
        result = {"structuredContent": {"results": found}}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})

    monkeypatch.setattr(signed_in, "handle", search)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "")

    assert main(["add", "outer"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "  1  Outer Wilds" and lines[9] == " 10  Outer Wilds"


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
