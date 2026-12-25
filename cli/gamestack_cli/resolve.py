from . import CliError
from .client import McpClient

PAGE_SIZE = 100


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


def game_id(client: McpClient, query: str) -> int:
    text = query.strip()
    if text.isdecimal():
        return int(text)
    if not text:
        raise CliError("Give a game name or id.")
    matches = list_games(client, search=text, include_hidden=True)["games"]
    exact = [game for game in matches if game["name"].casefold() == text.casefold()]
    matches = exact or matches
    if not matches:
        raise CliError(f"No game in your library matches '{text}'.")
    if len(matches) > 1:
        raise AmbiguousGame(text, matches)
    return matches[0]["igdb_id"]


def _by_prefix(query: str, choices: list[dict], kind: str) -> dict:
    wanted = query.strip().casefold()
    exact = [choice for choice in choices if choice["name"].casefold() == wanted]
    found = exact or [choice for choice in choices if wanted and choice["name"].casefold().startswith(wanted)]
    if len(found) == 1:
        return found[0]
    names = ", ".join(choice["name"] for choice in (found or choices))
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
