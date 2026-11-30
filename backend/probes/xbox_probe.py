"""Check Xbox sign-in and library against Microsoft's and Xbox Live's real servers, without touching the database.

    cd backend && ../.venv/bin/python -m probes.xbox_probe [--redirect-uri URI] [--title ID] [--save DIR]

Needs XBOX_CLIENT_ID and XBOX_CLIENT_SECRET (your Azure app) in the environment. Prints a Microsoft login link; after
you sign in, copy the whole address of the page Microsoft sends you to (it can show an error page; the address is
what counts) and paste it at the hidden prompt. Then it checks the tokens, the Xbox authorization, the title history,
the achievements of one title and the playtime stat. Tokens, the xuid, the user hash and the gamertag are never printed
or saved.
"""

from __future__ import annotations

import argparse
import getpass
import secrets
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from app import xbox
from app.config import get_settings

from .common import Checklist, Redactor, check_hosts, field_names, step

DEFAULT_REDIRECT = "http://localhost:5173/api/auth/xbox/callback"
LOGIN_STEPS = """To sign in with Microsoft:
  1. Open this link in a browser and sign in with the Microsoft account that plays on Xbox:
     {url}
  2. Microsoft sends you to {redirect}. That page may fail to load; that is fine.
  3. Copy the whole address from the browser's address bar and paste it below.
Nothing is stored; the code is used once to read your Xbox library.
"""
SAMPLE_TITLES = 8
PLAYTIME_SAMPLE = 5


def upgraded(urls: list[Any]) -> list[str]:
    """Xbox serves http image links; the app stores them as https, so that is what the CSP check should see."""
    return [u.replace("http://", "https://", 1) for u in urls if isinstance(u, str) and u]


def parse_redirect(link: str, state: str) -> str:
    """The authorization code in the pasted address, after checking the state and Microsoft's error field."""
    query = parse_qs(urlparse((link or "").strip()).query)
    error = (query.get("error") or [""])[0]
    if error:
        raise xbox.XboxError(f"Microsoft answered with the error '{error}'")
    if (query.get("state") or [""])[0] != state:
        raise xbox.XboxError("the pasted address does not belong to this login; start the probe again")
    code = (query.get("code") or [""])[0]
    if not code:
        raise xbox.XboxError("the pasted address has no code; copy the address after Microsoft redirected you")
    return code


def sign_in(report: Checklist, redactor: Redactor, redirect_uri: str) -> xbox.XboxSession | None:
    state = secrets.token_urlsafe(16)
    verifier = secrets.token_urlsafe(64)
    redactor.add(state, verifier)
    print(LOGIN_STEPS.format(url=xbox.login_url(redirect_uri, state, verifier), redirect=redirect_uri), flush=True)
    link = getpass.getpass("Pasted address (hidden): ")
    code = step(report, "read the pasted address", lambda: parse_redirect(link, state), xbox.XboxError)
    if not code:
        return None
    redactor.add(code)
    tokens = step(
        report,
        "exchange the code for tokens",
        lambda: xbox.exchange_code(code, redirect_uri, verifier),
        xbox.XboxError,
        lambda t: "got an access token and a refresh token",
    )
    if not tokens:
        return None
    redactor.add(tokens["access_token"], tokens["refresh_token"])
    refreshed = step(
        report,
        "refresh the tokens",
        lambda: xbox.refresh_tokens(tokens["refresh_token"]),
        xbox.XboxError,
        lambda t: "the refresh token works and a new one was issued",
    )
    if refreshed:
        redactor.add(refreshed["access_token"], refreshed["refresh_token"])
        tokens = refreshed
    session = step(
        report,
        "get the Xbox identity (user token, then XSTS)",
        lambda: xbox.xbox_session(tokens["access_token"]),
        xbox.XboxError,
        lambda s: "got an xuid, a gamertag and a user hash",
    )
    if session:
        redactor.add(session.xuid, session.gamertag, session.user_hash, session.token)
    return session


def report_history(report: Checklist, titles: list[dict[str, Any]]) -> None:
    report.info("title fields", detail=field_names(titles))
    report.info("title types", detail=", ".join(sorted({str(t.get("type")) for t in titles})) or "none")
    report.info(
        "title devices", detail=", ".join(sorted({d for t in titles for d in t.get("devices") or []})) or "none"
    )
    report.info("titles with a scid", detail=sum(1 for t in titles if t.get("serviceConfigId")))
    report.info(
        "titles with achievements", detail=sum(1 for t in titles if (t.get("achievement") or {}).get("totalGamerscore"))
    )
    with_detail = [t for t in titles if t.get("detail")]
    report.info("detail fields", detail=field_names([t["detail"] for t in with_detail]))
    check_hosts(report, upgraded([t.get("displayImage") for t in titles]), "titlehub", "cover images")
    print(f"\nSample of {min(SAMPLE_TITLES, len(titles))} titles:")
    for title in titles[:SAMPLE_TITLES]:
        progress = title.get("achievement") or {}
        last = (title.get("titleHistory") or {}).get("lastTimePlayed")
        print(
            f"  - {title.get('name')} [{title.get('titleId')}] {title.get('type')} on "
            f"{', '.join(title.get('devices') or [])}; "
            f"achievements {progress.get('currentAchievements')}/{progress.get('totalAchievements')}, "
            f"gamerscore {progress.get('currentGamerscore')}/{progress.get('totalGamerscore')}, last played {last}"
        )


def pick_title(titles: list[dict[str, Any]], wanted: str | None) -> dict[str, Any] | None:
    if wanted:
        return next((t for t in titles if str(t.get("titleId")) == wanted), None)
    return next((t for t in titles if (t.get("achievement") or {}).get("totalGamerscore")), None)


def report_achievements(report: Checklist, title: dict[str, Any], items: list[dict[str, Any]]) -> None:
    earned = [i for i in items if i["earned"]]
    legacy = xbox.is_legacy(title)
    report.info(
        "achievements",
        detail=f"{len(items)} in total, {len(earned)} earned, {'Xbox 360' if legacy else 'Xbox One/Series'} endpoint",
    )
    report.info("with a description", detail=sum(1 for i in items if i["description"]))
    report.info("with an unlock time", detail=f"{sum(1 for i in earned if i['earned_at'])} of {len(earned)} earned")
    report.info("secret achievements", detail=sum(1 for i in items if i["hidden"]))
    rarity = sum(1 for i in items if i["rarity"] is not None)
    if rarity:
        report.passed("rarity present", detail=f"{rarity} of {len(items)}")
    else:
        report.warn("rarity missing", detail="the contract version may be too old, see xbox.ONE_CONTRACT")
    icons = [i["icon_url"] for i in items if i["icon_url"]]
    if icons:
        check_hosts(report, upgraded(icons), "achievements", "achievement icons")
    else:
        report.warn(
            "achievement icons", detail="none returned" + (" (Xbox 360 lists have no icon URL)" if legacy else "")
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--redirect-uri", default=DEFAULT_REDIRECT, help="a redirect URI registered in your Azure app")
    parser.add_argument("--title", help="title id whose achievements to read (default: the first with achievements)")
    parser.add_argument("--save", type=Path, help="write anonymised response samples to this folder")
    args = parser.parse_args(argv)

    settings = get_settings()
    redactor = Redactor(settings.xbox_client_secret)
    report = Checklist("Xbox probe", redactor, args.save)
    if not xbox.is_configured():
        report.fail("settings", detail="set XBOX_CLIENT_ID and XBOX_CLIENT_SECRET (your Azure app) in the environment")
        return report.finish()
    session = sign_in(report, redactor, args.redirect_uri)
    if not session:
        return report.finish()

    titles = step(
        report,
        "title history",
        lambda: xbox.fetch_title_history(session, xbox.DECORATIONS + ",detail"),
        xbox.XboxError,
        lambda r: f"{len(r)} title(s)",
    )
    if not titles:
        return report.finish()
    report.keep("titles", titles)
    report_history(report, titles)
    report.warn("owned library", detail="no endpoint found: Xbox title history lists played titles only")

    title = pick_title(titles, args.title)
    if title is None:
        report.fail("achievements", detail="no title with achievements found; pass --title ID")
    else:
        print(f"\nReading achievements of {title.get('name')} [{title.get('titleId')}]")
        items = step(
            report,
            "achievements of one title",
            lambda: xbox.fetch_achievements(session, str(title["titleId"]), xbox.is_legacy(title)),
            xbox.XboxError,
            lambda r: f"{len(r)} achievement(s)",
        )
        if items:
            report.keep("achievements", items)
            report_achievements(report, title, items)

    scids = [t["serviceConfigId"] for t in titles if t.get("serviceConfigId")][:PLAYTIME_SAMPLE]
    minutes = [
        step(
            report,
            "playtime stat (MinutesPlayed)",
            lambda scid=scid: xbox.fetch_minutes_played(session, scid),
            xbox.XboxError,
            lambda m: f"{m} minute(s)" if m is not None else "no value recorded",
        )
        for scid in scids
    ]
    if scids and not any(m for m in minutes):
        report.warn("playtime", detail=f"none of the first {len(scids)} titles has a MinutesPlayed value")
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
