"""Check the IGDB assumptions the app makes, against the real API. Nothing is stored (the query cache is bypassed).

    just igdb-probe --profile ID [--gog-id 1495134320] [--save DIR] [--verbose]

Uses the profile's IGDB credentials (or the instance ones from the environment) to get a Twitch token held in
memory only. Credentials and tokens are never printed. Exit code 1 on any FAIL.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from app import igdb, upcoming
from app.config import get_settings

from .common import Checklist, Redactor, http, json_of, profile_credentials, shape

GAMES = ("The Witcher 3: Wild Hunt", "Elden Ring", "Hades", "Celeste")
WITCHER_GOG_ID = "1495134320"  # The Witcher 3: Wild Hunt - Game of the Year Edition


class Client:
    def __init__(self, client_id: str, token: str, verbose: bool):
        self.client_id, self.token, self.verbose = client_id, token, verbose

    def query(self, endpoint: str, text: str) -> tuple[Any, Any]:
        time.sleep(igdb._MIN_INTERVAL)  # IGDB allows 4 requests per second
        response = http(
            "POST", f"{get_settings().igdb_base_url}/{endpoint}", content=text,
            headers={
                "Client-ID": self.client_id,
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "text/plain",
            },
        )  # fmt: skip
        if self.verbose:
            print(f"        POST {endpoint} -> {response.status_code if response is not None else 'network error'}")
        return response, json_of(response)


def _rows(response, body) -> list[dict[str, Any]] | None:
    if response is None or response.status_code != 200 or not isinstance(body, list):
        return None
    return [r for r in body if isinstance(r, dict)]


def _bad(response, body) -> str:
    return f"HTTP {response.status_code if response is not None else 'network error'}, {shape(body)}"


def run(client: Client, gog_id: str, save: Path | None, redactor: Redactor) -> int:
    report = Checklist("IGDB probe", redactor, save)

    # external game sources
    where = "igdb.EXTERNAL_GOG / EXTERNAL_STEAM / EXTERNAL_PLAYSTATION_STORE_US"
    response, body = client.query("external_game_sources", "fields name; limit 500;")
    sources = _rows(response, body)
    if sources is None:
        report.warn("external_game_sources unavailable; source ids unverified", where, _bad(response, body))
    else:
        names = {r.get("id"): str(r.get("name") or "") for r in sources}
        for const, label, expect in (
            (igdb.EXTERNAL_STEAM, "EXTERNAL_STEAM", "steam"),
            (igdb.EXTERNAL_GOG, "EXTERNAL_GOG", "gog"),
            (igdb.EXTERNAL_PLAYSTATION_STORE_US, "EXTERNAL_PLAYSTATION_STORE_US", "playstation"),
        ):
            name = names.get(const, "(missing)")
            (report.passed if expect in name.casefold() else report.fail)(f"{label} = {const} is '{name}'", where)

    # GOG ids
    where = "igdb.external_game_map"
    query = (
        f'fields uid,game.name,external_game_source; where uid = ("{gog_id}") '
        f"& external_game_source = {igdb.EXTERNAL_GOG}; limit 10;"
    )
    response, body = client.query("external_games", query)
    rows = _rows(response, body)
    if rows is None:
        report.fail("external_games query (the form the sync uses)", where, _bad(response, body))
    elif rows:
        games = sorted(
            {str((r.get("game") or {}).get("name") if isinstance(r.get("game"), dict) else r.get("game")) for r in rows}
        )
        report.passed(
            f"GOG product id {gog_id} resolves, so uid is the GOG product id",
            where,
            f"{len(rows)} row(s) -> {', '.join(games)}",
        )
        if (
            len(
                {
                    str((r.get("game") or {}).get("id") if isinstance(r.get("game"), dict) else r.get("game"))
                    for r in rows
                }
            )
            > 1
        ):
            report.warn("the id maps to several IGDB games (the app would ask for manual matching)", where)
        report.keep("external_games_gog", rows)
    else:
        report.warn(f"GOG product id {gog_id} not found; trying a name search to see what uid looks like", where)
        response, body = client.query(
            "external_games",
            f'fields uid,name,game.name,url; where game.name ~ *"Witcher 3"* '
            f"& external_game_source = {igdb.EXTERNAL_GOG}; limit 5;",
        )
        rows = _rows(response, body) or []
        if rows:
            report.warn(
                "GOG rows exist but not with that product id: uid may be a slug or another id",
                where,
                "; ".join(f"uid {r.get('uid')!r}" for r in rows),
            )
        else:
            report.fail(
                "no GOG external game found for The Witcher 3 at all (source 5 or the query form is wrong)", where
            )

    # time to beat
    where = "igdb.fetch_time_to_beat"
    ids: dict[int, str] = {}
    for name in GAMES:
        response, body = client.query(
            "games",
            f'fields name,total_rating_count; where name = "{name}" & total_rating_count != null; '
            "sort total_rating_count desc; limit 1;",
        )
        for row in _rows(response, body) or []:
            ids[int(row["id"])] = str(row.get("name"))
    if not ids:
        report.fail("could not look up the sample games", where)
    else:
        response, body = client.query(
            "game_time_to_beats",
            f"fields game_id,hastily,normally,completely,count; where game_id = ({','.join(map(str, ids))}); limit 50;",
        )
        rows = _rows(response, body)
        if rows is None:
            report.fail("game_time_to_beats query", where, _bad(response, body))
        elif not rows:
            report.fail("game_time_to_beats returned no rows for well-known games", where)
        else:
            fields = sorted({k for r in rows for k in r})
            missing = {"game_id", "hastily", "normally", "completely", "count"} - set(fields)
            (report.warn if missing else report.passed)(
                "game_time_to_beats fields",
                where,
                ("missing " + ", ".join(sorted(missing))) if missing else ", ".join(fields),
            )
            normals = [r["normally"] for r in rows if isinstance(r.get("normally"), (int, float)) and r["normally"] > 0]
            if normals:
                median = statistics.median(normals)
                summary = "; ".join(
                    f"{ids.get(int(r['game_id']), r['game_id'])}: normally {r.get('normally')}"
                    for r in rows
                    if "game_id" in r
                )
                if median >= 3600:
                    report.passed("values are seconds (median 'normally' is over an hour)", where, summary)
                else:
                    report.fail("values do not look like seconds (the app stores them as seconds)", where, summary)
            else:
                report.warn("no 'normally' values to judge the unit", where)
            per_game: dict[Any, int] = {}
            for r in rows:
                per_game[r.get("game_id")] = per_game.get(r.get("game_id"), 0) + 1
            if any(n > 1 for n in per_game.values()):
                report.info("several rows per game occur (the app keeps the one with most submissions)", where)
            report.keep("game_time_to_beats", rows)

    # release date formats
    where = "upcoming.FORMATS / upcoming._format_id"
    now = int(time.time())
    response, body = client.query(
        "release_dates", f"fields date,human,y,m,date_format,game.name; where date > {now}; sort date asc; limit 200;"
    )
    rows = _rows(response, body)
    if rows is None:
        report.fail("release_dates query for upcoming games", where, _bad(response, body))
    elif not rows:
        report.warn("no upcoming release dates returned", where)
    else:
        kinds = sorted({type(r.get("date_format")).__name__ for r in rows})
        formats = sorted({upcoming._format_id(r) for r in rows if upcoming._format_id(r) is not None})
        known = set(upcoming.FORMATS) | {upcoming.TBD_FORMAT}
        if not formats:
            report.fail(
                "release_dates rows carry no usable date_format",
                where,
                f"value types: {', '.join(kinds)}; fields {', '.join(sorted({k for r in rows for k in r}))}",
            )
        elif set(formats) - known:
            report.fail("date_format has values the app does not know", where, f"seen {formats}, known {sorted(known)}")
        else:
            report.passed(
                "date_format is an integer id within 0-7", where, f"seen {formats} (value type {'/'.join(kinds)})"
            )
        if "dict" in kinds:
            report.info("date_format came back as an object (the app unwraps `id`)", where)
        report.info(
            "sample of upcoming rows",
            where,
            "; ".join(f"{r.get('human')} (format {r.get('date_format')})" for r in rows[:5]),
        )
        report.keep("release_dates_upcoming", rows)
    return report.finish()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", type=int, required=True, help="profile whose IGDB credentials to use")
    parser.add_argument(
        "--gog-id", default=WITCHER_GOG_ID, help=f"GOG product id to look up (default {WITCHER_GOG_ID})"
    )
    parser.add_argument("--save", type=Path, help="write responses to this folder")
    parser.add_argument("--verbose", action="store_true", help="print each request's endpoint and HTTP status")
    args = parser.parse_args(argv)
    try:
        creds = profile_credentials(args.profile, "igdb")
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    client_id, secret = creds.get("client_id", ""), creds.get("client_secret", "")
    if not client_id or not secret:
        print("Error: this profile has no IGDB credentials (and none in the environment)", file=sys.stderr)
        return 2
    redactor = Redactor(client_id, secret)
    response = http(
        "POST",
        get_settings().twitch_token_url,
        data={"client_id": client_id, "client_secret": secret, "grant_type": "client_credentials"},
    )
    body = json_of(response)
    if response is None or response.status_code != 200 or not isinstance(body, dict) or not body.get("access_token"):
        print(f"  FAIL  Twitch token: HTTP {getattr(response, 'status_code', 'network error')}", file=sys.stderr)
        return 1
    redactor.add(body["access_token"])
    return run(Client(client_id, body["access_token"], args.verbose), args.gog_id.strip(), args.save, redactor)


if __name__ == "__main__":
    sys.exit(main())
