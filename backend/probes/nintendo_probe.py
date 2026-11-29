"""Check Nintendo Switch play history against Nintendo's real servers, without touching the database.

    cd backend && ../.venv/bin/python -m probes.nintendo_probe [--print-session-token] [--save DIR]

Asks for the link copied from Nintendo's "Select this account" button (input hidden), or reads the session
token from $NINTENDO_SESSION_TOKEN to skip the login. Only the Nintendo Switch Parental Controls app API
reports play history, and it needs a console linked to Parental Controls. Tokens, the session token and
account or device ids are never printed or saved, except the session token with --print-session-token.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

from app import nintendo
from app.matching import title_variants

from .common import Checklist, Redactor

LOGIN_STEPS = """To link your Nintendo Account:
  1. Open this link in a browser and sign in:
     {url}
  2. On the "Select this account" page, right-click the button and copy the link address
     (it starts with npf{client}://auth#session_token_code=...). Do not click the button.
  3. Paste that link below.
Nothing is stored; the code is used once to read your play history.
"""
SESSION_TOKEN_WARNING = """WARNING: anyone with this session token can read your Nintendo data for about two years.
Keep it private. Reuse it with: NINTENDO_SESSION_TOKEN=<token> just nintendo-probe"""
TITLE_ID = re.compile(r"0100[0-9A-F]{12}")
SAMPLE_SIZE = 8


def step(report: Checklist, name: str, action: Callable[[], Any], describe: Callable[[Any], str] = lambda _: "") -> Any:
    """Run one probe step: PASS with a description of the result, or FAIL with the error. Returns the result."""
    try:
        result = action()
    except nintendo.NintendoError as exc:
        report.fail(name, detail=exc)
        return None
    except Exception as exc:  # report anything, this is a diagnostic tool
        report.fail(name, detail=f"unexpected {type(exc).__name__}: {exc}")
        return None
    report.passed(name, detail=describe(result))
    return result


def field_names(rows: list[Any]) -> str:
    return ", ".join(sorted({key for row in rows if isinstance(row, dict) for key in row})) or "none"


def hours(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}m"


def sign_in(report: Checklist, redactor: Redactor) -> str | None:
    session_token = os.environ.get("NINTENDO_SESSION_TOKEN", "").strip()
    if session_token:
        redactor.add(session_token)
        report.info("sign in", detail="using NINTENDO_SESSION_TOKEN, login skipped")
        return session_token
    url, verifier = nintendo.login_request()
    print(LOGIN_STEPS.format(url=url, client=nintendo.CLIENT_ID), flush=True)
    link = getpass.getpass("Pasted link (hidden): ")
    try:
        code = nintendo.parse_redirect(link)
    except ValueError as exc:
        report.fail("read the pasted link", detail=exc)
        return None
    redactor.add(code, verifier)
    report.passed("read the pasted link", detail="found a session token code")
    token = step(
        report,
        "exchange the code for a session token",
        lambda: nintendo.exchange_session_token(code, verifier),
        lambda t: "got a session token",
    )
    redactor.add(token)
    return token


def report_titles(report: Checklist, games: dict[str, dict[str, Any]]) -> None:
    named = [g for g in games.values() if g["title"]]
    report.info("played titles", detail=f"{len(games)} with playtime, {len(named)} with a name")
    report.info("titles with playtime", detail=sum(1 for g in games.values() if g["minutes"] > 0))
    report.info("titles with first/last played", detail=sum(1 for g in games.values() if g["first"] and g["last"]))
    ids = list(games)
    well_formed = sum(1 for i in ids if TITLE_ID.fullmatch(i))
    base = sum(1 for i in ids if i.endswith("000"))
    report.info(
        "title id format",
        detail=f"{well_formed} of {len(ids)} look like 16-digit hex Switch ids (0100...); "
        f"{base} end in 000 (base game). IGDB has no Switch title ids, so match by name",
    )
    print(
        f"\nSample of {min(SAMPLE_SIZE, len(games))} titles (first/last are days with playtime in the history window):"
    )
    ranked = sorted(games.items(), key=lambda item: item[1]["last"], reverse=True)[:SAMPLE_SIZE]
    for app_id, game in ranked:
        name = game["title"] or "(no name, id only)"
        print(
            f"  - {name} [{app_id}] {hours(game['minutes'])} over {game['days']} day(s), "
            f"first {game['first']}, last played {game['last']}"
            + (f" -> searches IGDB for {title_variants(game['title'])}" if game["title"] else "")
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--print-session-token", action="store_true", help="print the session token to reuse it")
    parser.add_argument("--save", type=Path, help="write anonymised response samples to this folder")
    args = parser.parse_args(argv)

    redactor = Redactor()
    report = Checklist("Nintendo Switch probe", redactor, args.save)
    session_token = sign_in(report, redactor)
    if not session_token:
        return report.finish() or 1
    if args.print_session_token:
        print(f"\nSession token: {session_token}\n{SESSION_TOKEN_WARNING}\n")
    id_token = step(
        report, "get an id token", lambda: nintendo.fetch_id_token(session_token), lambda t: "got an id token"
    )
    if not id_token:
        return report.finish() or 1
    redactor.add(id_token)

    devices = step(
        report,
        "list consoles linked to Parental Controls",
        lambda: nintendo.fetch_device_ids(id_token),
        lambda r: f"{len(r)} console(s)",
    )
    if not devices:
        if devices is not None:
            report.fail(
                "no console is linked to Parental Controls",
                detail="link one in the Nintendo Switch Parental Controls app",
            )
        return report.finish() or 1
    redactor.add(*devices)

    def collect(name: str, fetch: Callable[[str, str], list[dict[str, Any]]], describe: Callable[[Any], str]) -> list:
        rows: list[dict[str, Any]] = []
        for device_id in devices:
            rows += step(report, name, lambda: fetch(id_token, device_id), describe) or []
        return rows

    daily = collect("daily summaries", nintendo.fetch_daily_summaries, lambda r: f"{len(r)} day(s)")
    monthly = collect("monthly summaries", nintendo.fetch_monthly_summaries, lambda r: f"{len(r)} month(s)")
    known = collect(
        "apps known to Parental Controls",
        nintendo.fetch_known_apps,
        lambda r: f"{len(r)} app(s); fields {field_names(r)}",
    )
    report.keep("daily", daily)
    report.keep("monthly", monthly)
    report.keep("known_apps", known)

    played_rows = [g for d in daily for p in d.get("players") or [] for g in p.get("playedGames") or []]
    report.info(
        "daily played-game fields",
        detail=field_names(played_rows) + "; meta: " + field_names([g.get("meta") for g in played_rows]),
    )
    report.info("monthly fields", detail=", ".join(sorted({k for m in monthly for k in m})) or "none")
    report.warn("owned library", detail="no endpoint found: Parental Controls reports played titles only")

    minutes, titles = nintendo.daily_minutes(daily, monthly)
    titles = {**{a["applicationId"]: a["title"] for a in known if a.get("applicationId") and a.get("title")}, **titles}
    games = nintendo.played_titles(minutes, titles)
    if games:
        report.passed("combined play history", detail=f"{len(games)} titles")
        report_titles(report, games)
    else:
        report.fail("combined play history", detail="no playtime found in the daily or monthly summaries")
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
