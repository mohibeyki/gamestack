import unicodedata

from . import CliError, output
from .client import McpClient

PAGE_SIZE = 100
APOSTROPHES = "'\u2018\u2019"


class AmbiguousGame(CliError):
    def __init__(self, query: str, games: list[dict]):
        super().__init__(f"Several games match '{query}'. Use an id.")
        self.games = games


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


def folded(text: str) -> str:
    spaced = "".join(" " if unicodedata.category(c) == "So" else c for c in text)
    kept = "".join(
        c if c.isalnum() else " "
        for c in unicodedata.normalize("NFKD", spaced)
        if c not in APOSTROPHES and not unicodedata.combining(c)
    )
    return " ".join(kept.casefold().split()) or text.strip().casefold()


def game_id(client: McpClient, query: str) -> int:
    text = query.strip()
    if not text:
        raise CliError("Give a game name or id.")
    found = _search(client, text)
    wanted = folded(text)
    matches = [game for game in found if folded(game["name"]) == wanted]
    if text.isdecimal():
        number = int(text)
        if number < 1:
            raise CliError("A game id is a number above 0.")
        library = list_games(client, include_hidden=True)["games"]
        matches += [game for game in library if game["igdb_id"] == number and game not in matches]
        if not matches:
            return number
    matches = matches or [game for game in found if folded(game["name"]).startswith(wanted)] or found
    if not matches:
        raise CliError(f"No game in your library matches '{text}'.")
    if len(matches) > 1:
        raise AmbiguousGame(text, matches)
    return matches[0]["igdb_id"]


def refuse_split_name(client: McpClient, name: str, first_word: str) -> None:
    joined = f"{name} {first_word}"
    if folded(joined) != folded(name) and _search(client, joined):
        raise CliError('Nothing changed. Put quotes around the name and the text: gamestack note "NAME" "TEXT"')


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
