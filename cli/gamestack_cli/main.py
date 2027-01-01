import argparse
import math
import os
import sys

import httpx

from . import VERSION, CliError, client, commands, output, views
from .config import chosen_server, is_loopback
from .resolve import AmbiguousGame
from .store import open_store

STORES = ["steam", "psn", "gog", "nintendo", "xbox"]
SORTS = ["name", "rating", "critic_score", "time_to_beat", "playtime", "release_date", "added"]
MAX_LIMIT = 200
MAX_PORT = 65535
MAX_SUGGEST_HOURS = 100
MAX_SUGGEST_ROUND = 50


def _limit(maximum: int | None = None):
    def parse(text: str) -> int:
        value = int(text)
        if value < 1 or (maximum and value > maximum):
            allowed = f"from 1 to {maximum}" if maximum else "above 0"
            raise argparse.ArgumentTypeError(f"use a number {allowed}")
        return value

    return parse


def _hours(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("use a number of hours, 0 or more")
    return value


def build_parser() -> argparse.ArgumentParser:
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--server", default=argparse.SUPPRESS, help="Gamestack server address")
    readable = argparse.ArgumentParser(add_help=False, parents=[shared])
    readable.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")

    parser = argparse.ArgumentParser(prog="gamestack", description="Your Gamestack library on the command line.")
    parser.add_argument("--server", help="Gamestack server address")
    parser.add_argument("--version", action="version", version=f"gamestack {VERSION}")
    parser.set_defaults(json=False)
    subcommands = parser.add_subparsers(metavar="COMMAND", required=True)

    def command(name, run, help, parent=shared, into=subcommands):
        added = into.add_parser(name, help=help, description=help, parents=[parent])
        added.set_defaults(run=run)
        return added

    login = command("login", commands.login, "Sign in with your browser")
    login.add_argument("--read-only", action="store_true", help="ask for read access only")
    login.add_argument("--port", type=_limit(MAX_PORT), help="port for the answer from the browser (default: any free)")
    command("logout", commands.logout, "Sign out")
    command("whoami", commands.whoami, "Show the server and your access", readable)
    command("status", commands.status, "Show a summary of your library", readable)

    ls = command("ls", commands.ls, "List games", readable)
    ls.add_argument("text", nargs="*", help="part of the name")
    ls.add_argument("--status")
    ls.add_argument("--store")
    ls.add_argument("--genre")
    ls.add_argument("--max-hours", type=_hours, help="longest time to beat")
    ls.add_argument("--backlog", action="store_true", help="only games still to play")
    ls.add_argument("--sort", choices=SORTS)
    amount = ls.add_mutually_exclusive_group()
    amount.add_argument(
        "--limit", type=_limit(), help=f"how many games to show (default: {commands.DEFAULT_LIST_LIMIT})"
    )
    amount.add_argument("--all", action="store_true", help="show every game")

    def takes_game(added):
        added.add_argument("game", nargs="+", metavar="GAME", help="name or id of one game")
        return added

    takes_game(command("show", commands.show, "Show one game", readable))

    move = takes_game(command("move", commands.move, "Move one game to a status"))
    move.add_argument("status", metavar="STATUS")

    rate = takes_game(command("rate", commands.rate, "Rate one game"))
    rate.add_argument("rating", choices=["1", "2", "3", "4", "5", "none"])

    note = command("note", commands.note, "Replace the note of a game")
    note.add_argument("game", metavar="GAME", help="name or id; use quotes for several words")
    note.add_argument("text", nargs="+", metavar="TEXT")

    add = command("add", commands.add, "Search for a game and add it")
    add.add_argument("text", nargs="*", metavar="TEXT")
    add.add_argument("--id", type=_limit(), help="IGDB id to add without a search")
    add.add_argument("--status")

    up_next = command("next", commands.next_games, "Show or change Up Next", readable)
    actions = up_next.add_subparsers(metavar="add|remove|clear")
    queue = takes_game(command("add", commands.next_add, "Add one game to Up Next", readable, actions))
    queue.add_argument("--first", action="store_true", help="put it at the top")
    takes_game(command("remove", commands.next_remove, "Remove one game from Up Next", readable, actions))
    command("clear", commands.next_clear, "Empty Up Next", readable, actions)

    suggest = command("suggest", commands.suggest, "Suggest what to play next", readable)
    suggest.add_argument("--hours", type=_limit(MAX_SUGGEST_HOURS), help="only games with at most this many hours left")
    suggest.add_argument("--store", type=str.lower, choices=STORES, help="only games owned in this store")
    suggest.add_argument("--more", type=_limit(MAX_SUGGEST_ROUND), metavar="N", help="show the Nth other set")

    upcoming = command("upcoming", commands.upcoming, "Show coming releases", readable)
    upcoming.add_argument("--limit", type=_limit(MAX_LIMIT))

    together = command("together", commands.together, "Find games to play with other people", readable)
    together.add_argument("people", nargs="*", metavar="PERSON")
    together.add_argument("--multiplayer", action="store_true", help="only multiplayer games")
    together.add_argument("--limit", type=_limit(views.MAX_TOGETHER))
    return parser


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def _network_problem(error: httpx.HTTPError, origin: str) -> str:
    if "CERTIFICATE_VERIFY_FAILED" in str(error):
        return f"The certificate of {origin} is not valid."
    if isinstance(error, httpx.TimeoutException) and not isinstance(error, httpx.ConnectTimeout):
        return f"{origin} did not answer in time. A change may have been saved. Check before you try again."
    return f"Cannot reach {origin}."


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    origin = None
    try:
        origin = chosen_server(args.server)
        with client.new_http_client(is_loopback(origin)) as http:
            args.run(commands.Context(origin, http, open_store(origin)), args)
        sys.stdout.flush()
    except AmbiguousGame as error:
        return _fail(f"{error}\n{views.candidates(error.games)}")
    except CliError as error:
        return _fail(" ".join(output.clean(str(error)).split()))
    except httpx.HTTPError as error:
        return _fail(_network_problem(error, origin))
    except (KeyboardInterrupt, EOFError):
        return _fail("\nCancelled.")
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except Exception as error:
        return _fail(f"Something went wrong ({type(error).__name__}).")
    return 0
