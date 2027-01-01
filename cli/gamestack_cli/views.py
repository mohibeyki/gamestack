from itertools import groupby

from . import output

ACCESS_LABELS = {"write": "read and change", "read": "read only"}
MAX_TOGETHER = 100


def hours(value: float | None) -> str:
    return "-" if value is None else f"{value:g} h"


def count(number: int, noun: str = "game") -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def rating(value: int | None) -> str:
    return "-" if value is None else f"{value}/5"


def whoami(data: dict) -> None:
    output.fields(
        [
            ("Signed in as", data["person"]),
            ("Server", data["server"]),
            ("Access", ACCESS_LABELS[data["access"]]),
            ("Sign-in", "signed in" if data["signed_in"] else "not needed"),
        ]
    )


def _goal(goal: dict) -> str:
    return f"{goal['done']} of {goal['goal']}" if goal["goal"] else str(goal["done"])


def overview(data: dict) -> None:
    goals = data["goals"]
    average = data["rating_average"]
    output.heading(count(data["total_games"]))
    output.table(["STATUS", "GAMES"], [[item["name"], str(item["count"])] for item in data["statuses"]])
    print()
    output.fields(
        [
            ("Up Next", ", ".join(game["name"] for game in data["up_next"]) or "empty"),
            (f"Finished {goals['year']}", _goal(goals["finished"])),
            (f"Platinums {goals['year']}", _goal(goals["platinums"])),
            ("Played", f"{count(data['played_games'])}, {hours(data['playtime_hours'])}"),
            ("Backlog", f"{count(data['backlog_games'])}, {hours(data['backlog_hours_to_beat'])} to beat"),
            ("Rating", f"{average:g} of 5 over {count(data['rated_games'])}" if average is not None else None),
            ("Stores", ", ".join(data["connected_stores"])),
        ]
    )


def _game_table(games: list[dict], first: str, firsts: list[str]) -> None:
    output.table(
        [first, "NAME", "STATUS", "PLAYED", "TO BEAT", "RATING", "STORES"],
        [
            [
                label,
                game["name"],
                game["status"],
                hours(game["playtime_hours"]),
                hours(game["hours_to_beat"]),
                rating(game["my_rating"]),
                ", ".join(game["stores"]),
            ]
            for label, game in zip(firsts, games)
        ],
    )


def games(data: dict) -> None:
    if not data["games"]:
        print("No games match.")
        return
    _game_table(data["games"], "ID", [str(game["igdb_id"]) for game in data["games"]])
    _cut_off(data, "Use --all to see every game.")


def _cut_off(data: dict, hint: str) -> None:
    shown = len(data["games"])
    if data["total"] > shown:
        print(f"\nShowing {shown} of {data['total']} games. {hint}".rstrip())


def up_next(data: dict) -> None:
    if not data["games"]:
        print("Up Next is empty.")
        return
    _game_table(data["games"], "#", [str(number) for number in range(1, len(data["games"]) + 1)])


def candidates(found: list[dict]) -> str:
    lines = [f"{game['igdb_id']}  {output.clean(game['name'])}" for game in found]
    return "\n".join(f"  {line}" for line in output.capped(lines))


def game(data: dict) -> None:
    times = data["hours_to_beat"] or {}
    output.heading(data["name"])
    output.fields(
        [
            ("ID", data["igdb_id"]),
            ("Status", data["status"] or "not in your library"),
            ("Hidden", "yes" if data["hidden"] else None),
            ("Up Next", data["up_next_position"] and "yes"),
            ("My rating", data["my_rating"] and rating(data["my_rating"])),
            ("Target", data["target"]),
            ("Finished", data["finish_date"]),
            ("Released", data["release_date"]),
            ("Critics", data["critic_score"]),
            ("Genres", ", ".join(data["genres"])),
            ("Themes", ", ".join(data["themes"])),
            ("Modes", ", ".join(data["game_modes"])),
            (
                "To beat",
                ", ".join(
                    f"{label} {hours(times[key])}"
                    for key, label in (("hastily", "rushed"), ("normally", "normal"), ("completely", "complete"))
                    if times.get(key) is not None
                ),
            ),
            (
                "Stores",
                ", ".join(
                    f"{item['store']} {hours(item['playtime_hours'])}"
                    if item["playtime_hours"] is not None
                    else item["store"]
                    for item in data["stores"]
                ),
            ),
            (
                "Achievements",
                ", ".join(
                    f"{item['store']} {item['earned']}/{item['total']} ({item['percent']}%)"
                    for item in data["achievements"]
                ),
            ),
            ("DLC", ", ".join(data["dlc"])),
        ]
    )
    for title, text in (("Notes", data["notes"]), ("About", data["summary"])):
        if text:
            print()
            output.heading(title)
            output.paragraph(text)


def upcoming(data: dict) -> None:
    if not data["games"]:
        print("No upcoming games.")
        return
    for index, (group, found) in enumerate(groupby(data["games"], key=lambda item: item["group"])):
        if index:
            print()
        output.heading(group)
        output.table(
            ["DATE", "NAME", "PLATFORMS", "STATUS"],
            [[item["date_label"], item["title"], ", ".join(item["platforms"]), item["status"] or ""] for item in found],
        )
    _cut_off(data, "Use --limit to see more.")


def suggestions(data: dict) -> None:
    if not data["games"]:
        print("Nothing to suggest.")
        return
    output.table(
        ["ID", "NAME", "WHY", "REASON"],
        [[str(item["igdb_id"]), item["name"], item["label"], item["reason"]] for item in data["games"]],
    )


def together(data: dict) -> None:
    if not data["games"]:
        print("No games found.")
        return
    output.table(
        ["ID", "NAME", "WHY", "PEOPLE"],
        [
            [
                str(item["igdb_id"]),
                item["title"],
                item["reason"],
                ", ".join(f"{person['name']}: {person['status']}" for person in item["people"]),
            ]
            for item in data["games"]
        ],
    )
    _cut_off(data, "Use --limit to see more." if len(data["games"]) < MAX_TOGETHER else "")
