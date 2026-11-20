"""Check the PlayStation integration against Sony's real servers, without touching the database.

    cd backend && ../.venv/bin/python -m app.psn_probe [--save DIR] [--verbose]

Reads the NPSSO from $PSN_NPSSO, or asks for it (input hidden). Each step reports OK or the error, so a
change on Sony's side shows exactly where it broke. --save writes small anonymised samples of each
response (the first 20 games of each list, account ids removed) to help update the tests; review them
before committing. Tokens and the NPSSO are never printed or saved.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from . import psn

PRIVATE_KEYS = {"accountId", "onlineId", "npId", "accountUUID"}


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("<removed>" if k in PRIVATE_KEYS else _scrub(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


class Probe:
    def __init__(self, save: Path | None):
        self.save = save
        self.failures = 0

    def step(self, name: str, action: Callable[[], Any], describe: Callable[[Any], str] = lambda _: "") -> Any:
        try:
            result = action()
        except psn.PSNError as exc:
            self.failures += 1
            print(f"  FAIL  {name}: {exc}")
            return None
        except Exception as exc:  # report anything, this is a diagnostic tool
            self.failures += 1
            print(f"  FAIL  {name}: unexpected {type(exc).__name__}: {exc}")
            return None
        detail = describe(result)
        print(f"  OK    {name}{': ' + detail if detail else ''}")
        return result

    def keep(self, name: str, data: Any) -> None:
        if self.save is None or data is None:
            return
        self.save.mkdir(parents=True, exist_ok=True)
        sample = data[:20] if isinstance(data, list) else data
        (self.save / f"{name}.json").write_text(json.dumps(_scrub(sample), indent=2, default=str))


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--save", type=Path, help="write anonymised response samples to this folder")
    parser.add_argument("--verbose", action="store_true", help="print every request's path and HTTP status")
    args = parser.parse_args(argv)
    if args.verbose:
        _trace_requests()

    raw = os.environ.get("PSN_NPSSO") or getpass.getpass("NPSSO (hidden): ")
    try:
        npsso = psn.parse_npsso(raw)
    except ValueError as exc:
        print(f"  FAIL  NPSSO: {exc}")
        return 2

    probe = Probe(args.save)
    print("PlayStation probe")
    tokens = probe.step("sign in with the NPSSO", lambda: psn._exchange_npsso(npsso), lambda b: "got tokens")
    if not tokens:
        return 1
    token = tokens["access_token"]
    probe.step("read the online id", lambda: psn._fetch_online_id(token) or "(none)", lambda name: name)
    probe.step(
        "refresh the sign-in",
        lambda: psn._token_request(
            {"refresh_token": tokens["refresh_token"], "grant_type": "refresh_token", "scope": psn.SCOPE,
             "token_format": "jwt"}
        ),
        lambda b: f"new token valid for {int(b.get('expires_in', 0)) // 60} min",
    )  # fmt: skip

    played = probe.step("played games (PS4/PS5)", lambda: psn.fetch_played(token), lambda r: f"{len(r)} titles")
    purchased = probe.step(
        "purchased games (PS4/PS5)",
        lambda: psn.fetch_purchased(token),
        lambda r: f"{len(r)} games, {sum(1 for g in r if g.get('membership') == 'PS_PLUS')} from PS Plus",
    )
    trophies = probe.step("trophy lists (all consoles)", lambda: psn.fetch_trophy_titles(token), lambda r: f"{len(r)}")
    title_ids = sorted({str(t.get("titleId")) for t in (played or []) + (purchased or []) if t.get("titleId")})[:10]
    links = probe.step(
        "link games to trophy lists",
        lambda: psn.fetch_trophy_links(token, title_ids),
        lambda r: f"{sum(1 for v in r.values() if v)} of {len(r)} sampled titles have trophies",
    )
    for name, data in (("played", played), ("purchased", purchased), ("trophies", trophies), ("links", links)):
        probe.keep(name, data)

    merged = psn.merge_titles(played or [], purchased or [])
    attached = psn.attach_trophies(merged, trophies or [], links or {}) if trophies else 0
    print(f"\n{len(merged)} games after merging; {attached} trophy lists attached to a game")
    for entry in list(merged.values())[:8]:
        summary = psn._trophy_summary(entry["trophies"]) if entry["trophies"] else None
        trophy = f", trophies {summary['progress']}%{' platinum' if summary['platinum'] else ''}" if summary else ""
        print(
            f"  - {entry['title']} [{', '.join(sorted(entry['platforms'])) or '?'}] "
            f"{'/'.join(sorted(entry['sources']))}, {entry['playtime'] // 60}h{trophy}"
            f" -> searches IGDB for {psn.title_variants(entry['title'])}"
        )
    if args.save:
        print(f"\nSamples written to {args.save}. Review them before committing.")
    print("\nAll steps passed." if not probe.failures else f"\n{probe.failures} step(s) failed.")
    return 1 if probe.failures else 0


if __name__ == "__main__":
    sys.exit(main())
