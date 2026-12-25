import argparse
import os
import sys

import httpx

from . import VERSION, CliError, client, commands, output, views
from .config import chosen_server, is_loopback
from .resolve import AmbiguousGame
from .store import open_store

SORTS = ["name", "rating", "critic_score", "time_to_beat", "playtime", "release_date", "added"]
MAX_LIMIT = 200
MAX_TOGETHER = 100


def _limit(maximum: int):
    def parse(text: str) -> int:
        value = int(text)
        if not 1 <= value <= maximum:
            raise argparse.ArgumentTypeError(f"use a number from 1 to {maximum}")
        return value

    return parse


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
    command("logout", commands.logout, "Sign out")
    command("whoami", commands.whoami, "Show the server and your access", readable)
    command("status", commands.status, "Show a summary of your library", readable)

    ls = command("ls", commands.ls, "List games", readable)
    ls.add_argument("text", nargs="*", help="part of the name")
    ls.add_argument("--status")
    ls.add_argument("--store")
    ls.add_argument("--genre")
    ls.add_argument("--max-hours", type=float, help="longest time to beat")
    ls.add_argument("--backlog", action="store_true", help="only games still to play")
    ls.add_argument("--sort", choices=SORTS)
    ls.add_argument("--limit", type=_limit(MAX_LIMIT))

    command("show", commands.show, "Show one game", readable).add_argument("game", metavar="GAME")

    move = command("move", commands.move, "Move games to a status")
    move.add_argument("games", nargs="+", metavar="GAME")
    move.add_argument("status", metavar="STATUS")

    rate = command("rate", commands.rate, "Rate a game")
    rate.add_argument("game", metavar="GAME")
    rate.add_argument("rating", choices=["1", "2", "3", "4", "5", "none"])

    note = command("note", commands.note, "Replace the note of a game")
    note.add_argument("game", metavar="GAME")
    note.add_argument("text", nargs="+", metavar="TEXT")

    add = command("add", commands.add, "Search for a game and add it")
    add.add_argument("text", nargs="*", metavar="TEXT")
    add.add_argument("--id", type=int, help="IGDB id to add without a search")
    add.add_argument("--status")

    up_next = command("next", commands.next_games, "Show or set Up Next", readable)
    actions = up_next.add_subparsers(metavar="set")
    set_up_next = command("set", commands.next_set, "Replace Up Next", readable, actions)
    set_up_next.add_argument("games", nargs="+", metavar="GAME")

    upcoming = command("upcoming", commands.upcoming, "Show coming releases", readable)
    upcoming.add_argument("--limit", type=_limit(MAX_LIMIT))

    together = command("together", commands.together, "Find games to play with other people", readable)
    together.add_argument("people", nargs="*", metavar="PERSON")
    together.add_argument("--multiplayer", action="store_true", help="only multiplayer games")
    together.add_argument("--limit", type=_limit(MAX_TOGETHER))
    return parser


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    origin = None
    try:
        origin = chosen_server(args.server)
        with client.new_http_client(origin, is_loopback(origin)) as http:
            args.run(commands.Context(origin, http, open_store(origin)), args)
        sys.stdout.flush()
    except AmbiguousGame as error:
        return _fail(f"{error}\n{views.candidates(error.games)}")
    except CliError as error:
        return _fail(" ".join(output.clean(str(error)).split()))
    except httpx.HTTPError:
        return _fail(f"Cannot reach {origin}.")
    except (KeyboardInterrupt, EOFError):
        return _fail("\nCancelled.")
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except Exception as error:
        return _fail(f"Something went wrong ({type(error).__name__}).")
    return 0
