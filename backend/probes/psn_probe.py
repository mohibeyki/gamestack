"""Check the PlayStation integration against Sony's real servers, without touching the database.

    cd backend && ../.venv/bin/python -m probes.psn_probe [--save DIR] [--verbose]

Reads the NPSSO from $PSN_NPSSO, or asks for it (input hidden). Each step reports OK or the error, so a
change on Sony's side shows exactly where it broke. --save writes small anonymised samples of each
response (the first 20 games of each list, account ids removed) to help update the tests; review them
before committing. Tokens and the NPSSO are never printed or saved.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from app import psn
from app.matching import title_variants

from .common import Checklist, Redactor


def step(report: Checklist, name: str, action: Callable[[], Any], describe: Callable[[Any], str] = lambda _: "") -> Any:
    """Run one probe step: PASS with a description of the result, or FAIL with the error. Returns the result."""
    try:
        result = action()
    except psn.PSNError as exc:
        report.fail(name, detail=exc)
        return None
    except Exception as exc:  # report anything, this is a diagnostic tool
        report.fail(name, detail=f"unexpected {type(exc).__name__}: {exc}")
        return None
    report.passed(name, detail=describe(result))
    return result


def pick_trophy_lists(trophies: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    """One PS5-only, one PS4-only and one cross-gen (PS4,PS5) list, whichever the account has."""
    chosen: dict[str, dict[str, Any]] = {}
    for title in trophies:
        platforms = {p.strip().upper() for p in str(title.get("trophyTitlePlatform") or "").split(",") if p.strip()}
        kind = "cross-gen PS4+PS5" if {"PS4", "PS5"} <= platforms else "PS5" if platforms == {"PS5"} else (
            "PS4" if platforms == {"PS4"} else None
        )  # fmt: skip
        if kind and kind not in chosen and title.get("npCommunicationId"):
            chosen[kind] = title
    order = ["PS5", "PS4", "cross-gen PS4+PS5"]
    return [(kind, chosen[kind]) for kind in order if kind in chosen]


def _probe_get(token: str, url: str, params: dict[str, Any]) -> tuple[int | None, Any]:
    """One request without retries: (status, parsed body or None)."""
    try:
        response = psn._request("GET", url, params=params, headers={"Authorization": f"Bearer {token}"})
    except psn.PSNError:
        return None, None
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def check_trophy_details(report: Checklist, token: str, trophies: list[dict[str, Any]]) -> None:
    """The trophy detail endpoints (psn.fetch_trophy_list): the app's service name first, then the other."""
    where = "psn.fetch_trophy_list / trophy_service"
    lists = pick_trophy_lists(trophies)
    if not lists:
        report.warn("trophy details: no PS4/PS5 trophy list on the account to check", where)
        return
    base = f"{psn.get_settings().psn_api_url}/api/trophy/v1"
    for kind, title in lists:
        np_id = str(title["npCommunicationId"])
        path = f"npCommunicationIds/{psn.quote(np_id, safe='')}/trophyGroups/all/trophies"
        ours = psn.trophy_service(title.get("trophyTitlePlatform"))
        label = f"{kind} list ({title.get('trophyTitlePlatform')}), app uses npServiceName={ours}"
        worked = None
        for service in (ours, "trophy2" if ours == "trophy" else "trophy"):
            status, defined = _probe_get(token, f"{base}/{path}", {"npServiceName": service})
            if status == 200 and isinstance(defined, dict) and isinstance(defined.get("trophies"), list):
                worked = service
                break
            print(f"        {label}: npServiceName={service} -> HTTP {status}")
        if worked is None:
            report.fail(f"trophy details, {label}: neither service name works", where)
            continue
        if worked == ours:
            report.passed(f"trophy details, {label}: works", where)
        else:
            report.fail(
                f"trophy details, {label}: only npServiceName={worked} works; trophy_service is wrong for this kind",
                where,
            )
        listed = defined["trophies"]
        _, mine = _probe_get(token, f"{base}/users/me/{path}", {"npServiceName": worked})
        earned = (mine.get("trophies") if isinstance(mine, dict) else None) or []
        fields = sorted({k for t in listed if isinstance(t, dict) for k in t})
        expected = (
            sum((title.get("definedTrophies") or {}).values())
            if isinstance(title.get("definedTrophies"), dict)
            else None
        )
        total = defined.get("totalItemCount")
        detail = (
            f"{len(listed)} trophies, totalItemCount {total}, "
            f"nextOffset {defined.get('nextOffset')}, title says {expected}"
        )
        paged = (total is not None and total != len(listed)) or (expected is not None and expected != len(listed))
        report.add(
            "WARN" if paged else "PASS",
            f"trophy list size, {kind}: "
            f"{'paging params may be needed' if paged else 'one response holds the whole list'}"
            f" ({detail})",
            where,
        )
        if not listed:
            report.warn(f"trophy details, {kind}: the list came back empty; field checks skipped", where)
            continue
        missing = {"trophyId", "trophyType", "trophyName", "trophyDetail", "trophyIconUrl", "trophyHidden"} - set(
            fields
        )
        report.add(
            "FAIL" if missing else "PASS",
            f"definition fields, {kind}: {('missing ' + ', '.join(sorted(missing))) if missing else ', '.join(fields)}",
            where,
        )
        hidden = [t for t in listed if isinstance(t, dict) and t.get("trophyHidden")]
        if hidden:
            lacking = sorted(
                {f for t in hidden for f in ("trophyName", "trophyDetail", "trophyIconUrl") if not t.get(f)}
            )
            report.add(
                "WARN" if lacking else "PASS",
                f"hidden trophies, {kind}: {len(hidden)} hidden"
                f"; {('empty: ' + ', '.join(lacking)) if lacking else 'name, detail and icon all present'}",
                where,
            )
        else:
            report.info(f"hidden trophies, {kind}: none in this list (hidden field presence untested)", where)
        in_defined = sum(1 for t in listed if isinstance(t, dict) and "trophyEarnedRate" in t)
        in_mine = sum(1 for t in earned if isinstance(t, dict) and "trophyEarnedRate" in t)
        place = "definitions" if in_defined else "user response" if in_mine else "neither"
        report.add(
            "PASS" if place != "neither" else "WARN",
            f"trophyEarnedRate, {kind}: in {place}"
            f" ({in_defined}/{len(listed)} definitions, {in_mine}/{len(earned)} user rows)",
            "psn._rate",
        )
        report.keep(f"trophies_{kind.split()[0].lower()}", listed)


def check_trophy_groups(report: Checklist, token: str, trophies: list[dict[str, Any]]) -> None:
    """The trophy group endpoints (psn.fetch_trophy_groups): the names of the base game and each DLC pack."""
    where = "psn.fetch_trophy_groups"
    lists = pick_trophy_lists(trophies)
    if not lists:
        report.warn("trophy groups: no PS4/PS5 trophy list on the account to check", where)
        return
    base = f"{psn.get_settings().psn_api_url}/api/trophy/v1"
    for kind, title in lists:
        np_id = str(title["npCommunicationId"])
        path = f"npCommunicationIds/{psn.quote(np_id, safe='')}/trophyGroups"
        params = {"npServiceName": psn.trophy_service(title.get("trophyTitlePlatform"))}
        for label, url in (("definitions", f"{base}/{path}"), ("user progress", f"{base}/users/me/{path}")):
            status, body = _probe_get(token, url, params)
            groups = body.get("trophyGroups") if isinstance(body, dict) else None
            if status != 200 or not isinstance(groups, list):
                # Only the definitions are needed by the sync; without them groups show as "DLC 1", "DLC 2".
                report.add(
                    "FAIL" if label == "definitions" else "WARN",
                    f"trophy groups ({label}), {kind}: HTTP {status}, no trophyGroups list",
                    where,
                )
                continue
            fields = sorted({k for g in groups if isinstance(g, dict) for k in g})
            missing = {"trophyGroupId", "trophyGroupName"} - set(fields) if groups else set()
            report.add(
                "WARN" if not groups else "FAIL" if missing and label == "definitions" else "PASS",
                f"trophy groups ({label}), {kind}: {len(groups)} group(s)"
                f"{('; missing ' + ', '.join(sorted(missing))) if missing else ''}; fields {', '.join(fields)}",
                where,
            )


def _trace_requests() -> None:
    """Print method, host+path and status of every PlayStation request (no headers, bodies or tokens)."""
    original = psn._request

    def traced(method: str, url: str, **kwargs: Any):
        response = original(method, url, **kwargs)
        parts = urlparse(url)
        print(f"        {method} {parts.netloc}{parts.path} -> HTTP {response.status_code}")
        if response.status_code >= 400 and response.text.strip():
            # Sony's error text says why a request was refused; it carries no tokens.
            print(f"          {' '.join(response.text.split())[:400]}")
        return response

    psn._request = traced


NPSSO_STEPS = """To get an NPSSO code:
  1. Sign in at https://www.playstation.com/ (any page, so the browser holds your PlayStation sign-in).
  2. Open https://ca.account.sony.com/api/v1/ssocookie and copy the "npsso" value (the whole page text works too).
Nothing is stored; the code is used once to read your data.
"""


def profile_fields(token: str) -> str:
    """Which profile fields the account link needs came back. The values are account identifiers: never printed."""
    profile = psn._fetch_profile(token)
    if not profile:
        raise psn.PSNError("the profile request failed")
    missing = [name for name in ("online_id", "account_id") if not profile.get(name)]
    if missing:
        raise psn.PSNError(f"missing {', '.join(missing)}: linking PlayStation to an account would fail")
    return "online id and account id found (not shown)" + ("" if profile.get("avatar_url") else ", avatar missing")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", type=Path, help="write anonymised response samples to this folder")
    parser.add_argument("--verbose", action="store_true", help="print every request's path and HTTP status")
    args = parser.parse_args(argv)
    if args.verbose:
        _trace_requests()

    raw = os.environ.get("PSN_NPSSO")
    if not raw:
        print(NPSSO_STEPS, flush=True)
        raw = getpass.getpass("NPSSO (hidden): ")
    try:
        npsso = psn.parse_npsso(raw)
    except ValueError as exc:
        print(f"  FAIL  NPSSO: {exc}")
        return 2

    redactor = Redactor(npsso)
    report = Checklist("PlayStation probe", redactor, args.save)
    tokens = step(report, "sign in with the NPSSO", lambda: psn._exchange_npsso(npsso), lambda b: "got tokens")
    if not tokens:
        return 1
    token = tokens["access_token"]
    redactor.add(token, tokens.get("refresh_token"))
    profile = step(report, "read the profile (online id, account id, avatar)", lambda: profile_fields(token), str)
    if profile and "avatar missing" in profile:
        report.warn("profile avatar", detail="none on an allowed image host; the Account page shows an initial")
    step(report, 
        "refresh the sign-in",
        lambda: psn._token_request(
            {"refresh_token": tokens["refresh_token"], "grant_type": "refresh_token", "scope": psn.SCOPE,
             "token_format": "jwt"}
        ),
        lambda b: f"new token valid for {int(b.get('expires_in', 0)) // 60} min",
    )  # fmt: skip

    played = step(report, "played games (PS4/PS5)", lambda: psn.fetch_played(token), lambda r: f"{len(r)} titles")
    purchased = step(
        report,
        "purchased games (PS4/PS5)",
        lambda: psn.fetch_purchased(token),
        lambda r: f"{len(r)} games, {sum(1 for g in r if g.get('membership') == 'PS_PLUS')} from PS Plus",
    )
    trophies = step(
        report, "trophy lists (all consoles)", lambda: psn.fetch_trophy_titles(token), lambda r: f"{len(r)}"
    )
    title_ids = sorted({str(t.get("titleId")) for t in (played or []) + (purchased or []) if t.get("titleId")})[:10]
    links = step(
        report,
        "link games to trophy lists",
        lambda: psn.fetch_trophy_links(token, title_ids),
        lambda r: f"{sum(1 for v in r.values() if v)} of {len(r)} sampled titles have trophies",
    )
    if trophies:
        check_trophy_details(report, token, trophies)
        check_trophy_groups(report, token, trophies)
    for name, data in (("played", played), ("purchased", purchased), ("trophies", trophies), ("links", links)):
        report.keep(name, data)

    merged = psn.merge_titles(played or [], purchased or [])
    attached = psn.attach_trophies(merged, trophies or [], links or {}) if trophies else 0
    print(f"\n{len(merged)} games after merging; {attached} trophy lists attached to a game")
    for entry in list(merged.values())[:8]:
        summary = psn._trophy_summary(entry["trophies"]) if entry["trophies"] else None
        trophy = f", trophies {summary['progress']}%{' platinum' if summary['platinum'] else ''}" if summary else ""
        print(
            f"  - {entry['title']} [{', '.join(sorted(entry['platforms'])) or '?'}] "
            f"{'/'.join(sorted(entry['sources']))}, {entry['playtime'] // 60}h{trophy}"
            + (
                " -> skipped: app or non-game"
                if psn.looks_like_non_game(entry)
                else f" -> searches IGDB for {title_variants(entry['title'])}"
            )
        )
    return report.finish()


if __name__ == "__main__":
    sys.exit(main())
