"""Check the Steam Web API shapes the app relies on, against a real account. Nothing is stored.

    just steam-probe --profile ID [--app APPID ...] [--save DIR] [--verbose]
    just steam-probe --steamid ID --key KEY        (the key defaults to $STEAM_API_KEY)

Each line is PASS, WARN (works but differs from what the code expects, or could not be tested) or FAIL, with
the module and function that makes the assumption. The key and SteamID are never printed; --save writes the
responses with them removed. Exit code 1 on any FAIL.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

from app import steam
from app.config import get_settings

from .common import Checklist, Redactor, check_hosts, http, json_of, profile_credentials, shape

TRY_LIMIT = 25  # owned games tried (most played first) while looking for one with and one without achievements


def _call(path: str, params: dict[str, Any], verbose: bool, redactor: Redactor):
    response = http("GET", f"{get_settings().steam_api_url}/{path}", params=params)
    if verbose:
        status = response.status_code if response is not None else "network error"
        print(f"        GET {path} -> {status}")
    return response, json_of(response)


def classify_achievements(response, body: Any) -> tuple[str, str]:
    """('achievements'|'no_stats'|'private'|'other', Steam's own message) for a GetPlayerAchievements reply."""
    stats = body.get("playerstats") if isinstance(body, dict) else None
    stats = stats if isinstance(stats, dict) else {}
    message = str(stats.get("error") or "")
    if response is None:
        return "other", "network error"
    low = message.casefold()
    if any(h in low for h in steam.PRIVATE_HINTS) or response.status_code in (401, 403):
        return "private", message or f"HTTP {response.status_code}"
    if steam.NO_STATS in low or (response.status_code == 400 and not message):
        return "no_stats", message or "HTTP 400, no message"
    if response.status_code == 200 and isinstance(stats.get("achievements"), list) and stats["achievements"]:
        return "achievements", ""
    return "other", message or f"HTTP {response.status_code}"


def run(steam_id: str, key: str, apps: list[str], save: Path | None, verbose: bool) -> int:
    redactor = Redactor(steam_id, key)
    report = Checklist("Steam probe", redactor, save)
    creds = {"api_key": key, "steam_id": steam_id}

    # 1. owned games
    response, body = _call(
        "IPlayerService/GetOwnedGames/v0001/",
        {"key": key, "steamid": steam_id, "include_appinfo": "true", "include_played_free_games": "true",
         "include_extended_appinfo": "true", "format": "json"},
        verbose, redactor,
    )  # fmt: skip
    where = "steam._fetch_owned"
    games: list[dict[str, Any]] = []
    private_profile = False
    if response is None or response.status_code != 200:
        report.fail(
            "GetOwnedGames answers", where, f"HTTP {getattr(response, 'status_code', 'network error')} (check the key)"
        )
    else:
        result = body.get("response") if isinstance(body, dict) else None
        if isinstance(result, dict) and isinstance(result.get("games"), list):
            games = result["games"]
            count = result.get("game_count")
            fields = sorted({k for g in games[:50] for k in g})
            if count == len(games):
                report.passed("GetOwnedGames: response.games and game_count agree", where, f"{len(games)} games")
            else:
                report.fail(
                    "GetOwnedGames: game_count differs from the list length (sync would refuse)",
                    where,
                    f"{count} vs {len(games)}",
                )
            needed = {"appid", "name", "playtime_forever"}
            missing = needed - set(fields)
            (report.warn if missing else report.passed)(
                "GetOwnedGames: per-game fields",
                where,
                ("missing " + ", ".join(sorted(missing))) if missing else ", ".join(fields),
            )
            report.keep("owned_games", games)
        else:
            private_profile = isinstance(result, dict) and not result
            report.fail(
                "GetOwnedGames: no games list",
                where,
                "empty response: the profile's game details look private" if private_profile else shape(body),
            )

    # 2. GetPlayerAchievements
    where = "steam.fetch_player_achievements"
    ordered = sorted(games, key=lambda g: g.get("playtime_forever") or 0, reverse=True)
    candidates = list(dict.fromkeys([*apps, *(str(g["appid"]) for g in ordered[:TRY_LIMIT] if "appid" in g)]))
    found: dict[str, tuple[Any, Any, str]] = {}
    for app_id in candidates:
        if "achievements" in found and "no_stats" in found and (not apps or app_id not in apps):
            break
        response, body = _call(
            "ISteamUserStats/GetPlayerAchievements/v0001/",
            {"key": key, "steamid": steam_id, "appid": app_id, "format": "json"}, verbose, redactor,
        )  # fmt: skip
        kind, message = classify_achievements(response, body)
        if kind in ("achievements", "no_stats", "private") and kind not in found:
            found[kind] = (response, body, app_id)
        if kind == "other" and app_id in apps:
            report.fail(f"GetPlayerAchievements app {app_id}: unrecognised answer", where, f"{message}; {shape(body)}")
    if "achievements" in found:
        response, body, app_id = found["achievements"]
        items = body["playerstats"]["achievements"]
        fields = sorted({k for i in items for k in i})
        missing = {"apiname", "achieved", "unlocktime"} - set(fields)
        if missing:
            report.fail(f"GetPlayerAchievements app {app_id}: fields missing", where, ", ".join(sorted(missing)))
        else:
            report.passed(
                f"GetPlayerAchievements app {app_id}: apiname/achieved/unlocktime present",
                where,
                f"{len(items)} achievements, fields {', '.join(fields)}",
            )
        try:
            parsed = steam.summarize_achievements(steam.fetch_player_achievements(creds, app_id))
        except steam.SteamError as exc:
            report.fail("fetch_player_achievements parses it", where, f"SteamError: {exc}")
        else:
            (report.passed if parsed else report.fail)(
                "fetch_player_achievements parses it",
                where,
                f"{parsed[0]} of {parsed[1]} earned" if parsed else "returned nothing",
            )
        report.keep("player_achievements", body["playerstats"])
    else:
        report.fail(
            "GetPlayerAchievements: no game with achievements found",
            where,
            "pass --app APPID of a game you have achievements in" if games or apps else "no owned games to try",
        )
    if "no_stats" in found:
        response, body, app_id = found["no_stats"]
        message = (body or {}).get("playerstats", {}).get("error") if isinstance(body, dict) else None
        detail = f"app {app_id}: HTTP {response.status_code}, message {message!r}"
        try:
            ours = steam.fetch_player_achievements(creds, app_id)
        except steam.SteamError as exc:
            report.fail("game without stats: treated as 'no achievements'", where, f"{detail}; SteamError: {exc}")
        else:
            (report.passed if ours == [] else report.fail)(  # [] is the definitive "no achievements"
                "game without stats: recorded as definitively 'no achievements'", where, detail
            )
    else:
        report.warn(
            "no game without stats found among those tried (error shape unverified)",
            where,
            "pass --app APPID of a game without achievements",
        )
    if "private" in found:
        response, body, app_id = found["private"]
        message = (body or {}).get("playerstats", {}).get("error") if isinstance(body, dict) else None
        try:
            steam.fetch_player_achievements(creds, app_id)
            report.fail("private answer is reported as private", where, f"HTTP {response.status_code}, {message!r}")
        except steam.SteamError:
            report.passed("private profile answer recognised", where, f"HTTP {response.status_code}, {message!r}")
    elif private_profile:
        report.warn("profile looks private (empty owned-games response); achievements could not be tested", where)
    else:
        report.info("private-profile answer not testable (this profile is public)", where)

    # 3. schema
    where = "steam.fetch_schema"
    schema_app = found["achievements"][2] if "achievements" in found else (apps[0] if apps else None)
    definitions: list[dict[str, Any]] = []
    if schema_app:
        response, body = _call(
            "ISteamUserStats/GetSchemaForGame/v2/", {"key": key, "appid": schema_app, "l": "english"}, verbose, redactor
        )
        stats = ((body or {}).get("game") or {}).get("availableGameStats") if isinstance(body, dict) else None
        definitions = (stats or {}).get("achievements") if isinstance(stats, dict) else None
        if not isinstance(definitions, list) or not definitions:
            report.fail(
                f"GetSchemaForGame app {schema_app}: game.availableGameStats.achievements",
                where,
                f"HTTP {getattr(response, 'status_code', '?')}, {shape(body)}",
            )
            definitions = []
        else:
            fields = sorted({k for d in definitions for k in d})
            missing = {"name", "displayName", "icon", "icongray", "hidden"} - set(fields)
            (report.fail if missing else report.passed)(
                f"GetSchemaForGame app {schema_app}: name/displayName/icon/icongray/hidden",
                where,
                ("missing " + ", ".join(sorted(missing))) if missing else f"{len(definitions)} definitions",
            )
            hidden = [d for d in definitions if d.get("hidden")]
            if hidden:
                described = sum(1 for d in hidden if d.get("description"))
                report.info(
                    "hidden achievements in the schema carry a description"
                    if described
                    else "hidden achievements have no description in the schema",
                    where,
                    f"{described} of {len(hidden)} hidden have one (the UI withholds it until revealed)",
                )
            else:
                report.info(
                    "this game has no hidden achievements (hidden description presence untested)",
                    where,
                    "try another --app",
                )
            icons = [d[k] for d in definitions for k in ("icon", "icongray") if d.get(k)]
            check_hosts(report, icons, "main._SECURITY_HEADERS img-src", "achievement icons")
            report.keep("schema", definitions)
        # 4. global percentages
        response, body = _call(
            "ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/",
            {"gameid": schema_app, "format": "json"},
            verbose,
            redactor,
        )
        listed = (
            ((body or {}).get("achievementpercentages") or {}).get("achievements") if isinstance(body, dict) else None
        )
        where = "steam.fetch_schema (percentages)"
        if isinstance(listed, list) and listed and all("name" in i and "percent" in i for i in listed):
            kinds = sorted({type(i["percent"]).__name__ for i in listed})
            names = {i["name"] for i in listed}
            overlap = sum(1 for d in definitions if d.get("name") in names)
            report.passed(
                "GetGlobalAchievementPercentagesForApp: achievementpercentages.achievements[{name, percent}]",
                where,
                f"{len(listed)} entries, percent is {'/'.join(kinds)}, {overlap}"
                f" of {len(definitions)} schema names matched",
            )
            if overlap < len(definitions):
                report.warn("some schema achievements have no percentage (rarity stays empty for them)", where)
            report.keep("global_percentages", listed)
        else:
            report.fail(
                "GetGlobalAchievementPercentagesForApp shape",
                where,
                f"HTTP {getattr(response, 'status_code', '?')}, {shape(body)}",
            )
    else:
        report.warn("schema and percentages skipped: no game with achievements", where)

    # 5. wishlist
    where = "steam.fetch_wishlist"
    for label, params in (("with key", {"steamid": steam_id, "key": key}), ("without key", {"steamid": steam_id})):
        response, body = _call("IWishlistService/GetWishlist/v1/", params, verbose, redactor)
        result = body.get("response") if isinstance(body, dict) else None
        if response is None or response.status_code != 200:
            report.fail(
                f"GetWishlist {label}",
                where,
                f"HTTP {getattr(response, 'status_code', 'network error')} (a private wishlist may do this)",
            )
            continue
        items = result.get("items") if isinstance(result, dict) else None
        if isinstance(items, list):
            fields = sorted({k for i in items for k in i})
            missing = {"appid"} - set(fields)
            (report.fail if missing else report.passed)(
                f"GetWishlist {label}: response.items", where, f"{len(items)} items, fields {', '.join(fields)}"
            )
            if label == "with key":
                report.keep("wishlist", items)
        elif isinstance(result, dict) and not result:
            report.warn(
                f"GetWishlist {label}: empty object (empty wishlist, or a private one: Steam does not say which)", where
            )
        else:
            report.fail(f"GetWishlist {label}: unexpected shape", where, shape(body))
    return report.finish()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", type=int, help="read the SteamID and key saved for this profile")
    parser.add_argument("--steamid", help="SteamID64")
    parser.add_argument(
        "--key", help="Steam Web API key (default $STEAM_API_KEY); visible in shell history, prefer the variable"
    )
    parser.add_argument("--app", action="append", default=[], metavar="APPID", help="game to test (repeatable)")
    parser.add_argument("--save", type=Path, help="write responses with account ids removed to this folder")
    parser.add_argument("--verbose", action="store_true", help="print each request's path and HTTP status")
    args = parser.parse_args(argv)
    steam_id, key = args.steamid or "", args.key or os.environ.get("STEAM_API_KEY", "")
    if args.profile:
        try:
            saved = profile_credentials(args.profile, "steam")
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        steam_id, key = args.steamid or saved.get("steam_id") or steam_id, args.key or saved.get("api_key") or key
    if not steam_id or not key:
        print(
            "Error: need a SteamID and a key (--profile ID, or --steamid with --key or $STEAM_API_KEY)",
            file=sys.stderr,
        )
        return 2
    return run(steam_id.strip(), key.strip(), [a.strip() for a in args.app], args.save, args.verbose)


if __name__ == "__main__":
    sys.exit(main())
