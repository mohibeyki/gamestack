import shlex
import unicodedata

from . import CliError, output
from .client import McpClient

PAGE_SIZE = 100
SHELL_SPECIAL = set('"$`\\!')


class AmbiguousGame(CliError):
    def __init__(self, query: str, games: list[dict]):
        super().__init__(f"Several games match '{query}'. Use an id.")
        self.games = games


class UnknownGame(CliError):
    pass


def list_games(client: McpClient, wanted: int | None = None, **filters) -> dict:
    games: list[dict] = []
    while True:
        size = PAGE_SIZE if wanted is None else min(PAGE_SIZE, wanted - len(games))
        page = client.call("list_games", **filters, limit=size, offset=len(games))
        games += page["games"]
        total = page["total"]
        if not page["games"] or len(games) >= min(total, total if wanted is None else wanted):
            return {"total": total, "games": games}


def _search(client: McpClient, text: str) -> list[dict]:
    return list_games(client, search=text, include_hidden=True)["games"]


def _folded(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.replace("\u2019", "'").replace("\u2018", "'"))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()


def game_id(client: McpClient, query: str, partial: bool = True) -> int:
    text = query.strip()
    if not text:
        raise UnknownGame("Give a game name or id.")
    found = _search(client, text)
    wanted = _folded(text)
    exact = [game for game in found if _folded(game["name"]) == wanted]
    if text.isdecimal():
        number = int(text)
        if number < 1:
            raise UnknownGame("A game id is a number above 0.")
        if not exact:
            return number
        everything = list_games(client, include_hidden=True)["games"]
        matches = exact + [game for game in everything if game["igdb_id"] == number and game not in exact]
    elif partial:
        matches = exact or found
    else:
        matches = exact or [game for game in found if _folded(game["name"]).startswith(wanted)]
    if not matches:
        missing = "No game in your library matches" if partial else "No game name in your library starts with"
        raise UnknownGame(f"{missing} '{text}'.")
    if len(matches) > 1:
        raise AmbiguousGame(text, matches)
    return matches[0]["igdb_id"]


def _quoted(text: str) -> str:
    return shlex.quote(text) if SHELL_SPECIAL & set(text) else f'"{text}"'


def refuse_split_name(client: McpClient, words: list[str], command: str, rest: str) -> None:
    joined = " ".join(words)
    if len(words) < 2 or all(word.isdecimal() for word in words):
        return
    found = _search(client, joined)
    if found:
        starts = any(_folded(game["name"]).startswith(_folded(joined)) for game in found)
        name = joined if starts else found[0]["name"]
        raise CliError(f"Nothing changed. Put quotes around a name that has spaces: {command} {_quoted(name)} {rest}")


def game_ids(client: McpClient, names: list[str], command: str, rest: str = "") -> list[int]:
    refuse_split_name(client, names, command, rest)
    try:
        return [game_id(client, name, partial=False) for name in names]
    except AmbiguousGame as error:
        error.args = (f"Nothing changed. {error}",)
        raise
    except UnknownGame as error:
        hint = " Put quotes around a name that has spaces." if len(names) > 1 else ""
        raise CliError(f"Nothing changed. {error}{hint}") from error


def _by_prefix(query: str, choices: list[dict], kind: str) -> dict:
    wanted = query.strip().casefold()
    exact = [choice for choice in choices if choice["name"].casefold() == wanted]
    found = exact or [choice for choice in choices if wanted and choice["name"].casefold().startswith(wanted)]
    if len(found) == 1:
        return found[0]
    names = ", ".join(output.capped([choice["name"] for choice in (found or choices)]))
    problem = "Several match" if found else "Unknown"
    raise CliError(f"{problem} {kind} '{query}'. Choose one of: {names}.")


def status_name(client: McpClient, query: str | None) -> str | None:
    if query is None:
        return None
    return _by_prefix(query, client.call("library_overview")["statuses"], "status")["name"]


def person_ids(client: McpClient, names: list[str]) -> list[int]:
    if not names:
        return []
    people = client.call("list_people")["people"]
    chosen = [person["id"] for person in people if person["me"]]
    chosen += [_by_prefix(name, people, "person")["id"] for name in names]
    return list(dict.fromkeys(chosen))
