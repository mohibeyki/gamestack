import json
import sys
from dataclasses import dataclass
from datetime import date

import httpx

from . import CliError, auth, output, resolve, views
from .client import McpClient
from .config import remember_server

DEFAULT_LIST_LIMIT = 50
UP_NEXT_LIMIT = 5


@dataclass
class Context:
    origin: str
    http: httpx.Client
    store: object

    @property
    def mcp(self) -> McpClient:
        return McpClient(self.http, self.origin, self.store)


def _today() -> str:
    return date.today().isoformat()


def _show(args, data: dict, view) -> None:
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        view(output.clean(data))


def _say(message: str) -> None:
    print(output.clean(message))


def _person_name(context: Context) -> str | None:
    try:
        return context.mcp.call("library_overview").get("person")
    except (CliError, httpx.HTTPError):
        return None


def _remember(origin: str) -> None:
    try:
        remember_server(origin)
    except OSError as error:
        print(f"Could not save the server address ({type(error).__name__}). Use --server next time.", file=sys.stderr)


def login(context: Context, args) -> None:
    endpoints = auth.discover(context.http, context.origin)
    if endpoints is None:
        _remember(context.origin)
        print(f"{context.origin} has sign-in turned off. No login is needed.")
        return
    context.store.require_usable()
    previous = context.store.load()
    tokens = auth.login(context.http, endpoints, args.read_only, context.store.save, args.port)
    if previous:
        auth.revoke(context.http, previous)
    _remember(context.origin)
    access = "write" if auth.WRITE_SCOPE in tokens["scope"].split() else "read"
    name = _person_name(context)
    who = f"as {name} " if name else ""
    _say(f"Logged in {who}to {context.origin} ({views.ACCESS_LABELS[access]}).")


def logout(context: Context, args) -> None:
    tokens = context.store.load()
    if not tokens:
        print(f"You are not signed in to {context.origin}.")
        return
    revoked = auth.revoke(context.http, tokens)
    context.store.delete()
    if revoked:
        print(f"Signed out of {context.origin}.")
    else:
        print(
            "Signed out on this computer. The server did not confirm it, so remove the app under Connected apps in "
            "Settings."
        )


def whoami(context: Context, args) -> None:
    names = context.mcp.tool_names()
    data = {
        "person": context.mcp.call("library_overview").get("person"),
        "server": context.origin,
        "access": "write" if "move_games" in names else "read",
        "signed_in": context.store.load() is not None,
    }
    _show(args, data, views.whoami)


def status(context: Context, args) -> None:
    _show(args, context.mcp.call("library_overview", today=_today()), views.overview)


def ls(context: Context, args) -> None:
    mcp = context.mcp
    everything = args.all or (args.json and args.limit is None)
    data = resolve.list_games(
        mcp,
        None if everything else args.limit or DEFAULT_LIST_LIMIT,
        search=" ".join(args.text) or None,
        status=resolve.status_name(mcp, args.status),
        store=args.store,
        genre=args.genre,
        max_hours_to_beat=args.max_hours,
        backlog_only=args.backlog or None,
        sort=args.sort,
    )
    _show(args, data, views.games)


def show(context: Context, args) -> None:
    mcp = context.mcp
    _show(args, mcp.call("get_game", igdb_id=_one_game(mcp, args)), views.game)


def _one_game(mcp: McpClient, args) -> int:
    return resolve.game_id(mcp, " ".join(args.game))


def move(context: Context, args) -> None:
    mcp = context.mcp
    target = resolve.status_name(mcp, args.status)
    result = mcp.call("move_games", igdb_ids=[_one_game(mcp, args)], status=target, today=_today())
    for game in result["moved"]:
        _say(f"Moved {game['name']} to {game['status']}.")
    for game in result["already_there"]:
        _say(f"{game['name']} is already in {game['status']}.")


def rate(context: Context, args) -> None:
    mcp = context.mcp
    change = {"clear": ["my_rating"]} if args.rating == "none" else {"my_rating": int(args.rating)}
    result = mcp.call("update_game", igdb_id=_one_game(mcp, args), **change)
    if args.rating == "none":
        _say(f"Cleared the rating of {result['name']}.")
    else:
        _say(f"Rated {result['name']} {views.rating(result['my_rating'])}.")


def note(context: Context, args) -> None:
    mcp = context.mcp
    text = " ".join(args.text)
    change = {"notes": text} if text else {"clear": ["notes"]}
    if args.text[0]:
        resolve.refuse_split_name(mcp, args.game, args.text[0])
    result = mcp.call("update_game", igdb_id=resolve.game_id(mcp, args.game), **change)
    _say(f"{'Saved' if text else 'Cleared'} the note for {result['name']}.")


def _choose(found: list[dict]) -> int | None:
    interactive = sys.stdin.isatty()
    for number, game in enumerate(found, 1):
        year = f" ({game['release_year']})" if game["release_year"] else ""
        state = f"{game['status']}{', hidden' if game['hidden'] else ''}" if game["status"] else ""
        status = f"  [{output.clean(state)}]" if state else ""
        label = f"{number:>3}" if interactive else f"{game['igdb_id']:>8}"
        print(f"{label}  {output.clean(game['name'])}{year}{status}")
    if not interactive:
        raise CliError("Choose a game with gamestack add --id ID.")
    answer = input("Number (Enter to cancel): ").strip()
    if not answer:
        return None
    if not answer.isdecimal() or not 1 <= int(answer) <= len(found):
        raise CliError(f"Choose a number from 1 to {len(found)}.")
    return found[int(answer) - 1]["igdb_id"]


def add(context: Context, args) -> None:
    mcp = context.mcp
    target = resolve.status_name(mcp, args.status)
    chosen = args.id
    if chosen is None:
        query = " ".join(args.text).strip()
        if not query:
            raise CliError("Give a name to search for, or --id.")
        found = mcp.call("search_igdb", query=query)["results"]
        if not found:
            raise CliError(f"No game found for '{query}'.")
        chosen = _choose(found)
        if chosen is None:
            print("Nothing added.")
            return
    result = mcp.call("add_game", igdb_id=chosen, status=target)
    game = result["game"]
    if result["already_in_library"]:
        hidden = ", hidden" if game["hidden"] else ""
        _say(f"{game['name']} is already in your library ({game['status']}{hidden}).")
    else:
        _say(f"Added {game['name']} to {game['status']}.")


def next_games(context: Context, args) -> None:
    _show(args, context.mcp.call("get_up_next"), views.up_next)


def _up_next_ids(data: dict) -> list[int]:
    return [game["igdb_id"] for game in data["games"]]


def next_add(context: Context, args) -> None:
    mcp = context.mcp
    chosen = _one_game(mcp, args)
    current = mcp.call("get_up_next")
    ids = _up_next_ids(current)
    others = [game_id for game_id in ids if game_id != chosen]
    if args.first:
        wanted = [chosen, *others]
    else:
        wanted = ids if chosen in ids else [*ids, chosen]
    if wanted == ids:
        _show(args, current, views.up_next)
        return
    if len(wanted) > UP_NEXT_LIMIT:
        raise CliError(
            f"Nothing changed. Up Next is full ({UP_NEXT_LIMIT} games). Remove one with gamestack next remove GAME."
        )
    _show(args, mcp.call("set_up_next", igdb_ids=wanted), views.up_next)


def next_remove(context: Context, args) -> None:
    mcp = context.mcp
    chosen = _one_game(mcp, args)
    ids = _up_next_ids(mcp.call("get_up_next"))
    if chosen not in ids:
        raise CliError(f"Nothing changed. '{' '.join(args.game)}' is not in Up Next.")
    _show(args, mcp.call("set_up_next", igdb_ids=[game_id for game_id in ids if game_id != chosen]), views.up_next)


def next_clear(context: Context, args) -> None:
    _show(args, context.mcp.call("set_up_next", igdb_ids=[]), views.up_next)


def upcoming(context: Context, args) -> None:
    _show(args, context.mcp.call("upcoming_games", today=_today(), limit=args.limit), views.upcoming)


def together(context: Context, args) -> None:
    mcp = context.mcp
    data = mcp.call(
        "play_together",
        person_ids=resolve.person_ids(mcp, args.people) or None,
        multiplayer_only=args.multiplayer or None,
        limit=args.limit,
    )
    _show(args, data, views.together)


def suggest(context: Context, args) -> None:
    data = context.mcp.call("play_next", today=_today(), max_hours=args.hours, store=args.store, round=args.more)
    _show(args, data, views.suggestions)
