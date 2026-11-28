"""Check the GOG Galaxy endpoints the app relies on, against a real account. Nothing is stored.

    just gog-probe --profile ID [--save DIR]     (uses the profile's saved sign-in)
    just gog-probe --code CODE_OR_URL                          (tests the code exchange with a fresh login code)

The saved tokens are only read. A still-valid access token is used as it is. When it has expired the probe does
NOT refresh it: run a GOG sync in the app first (that refreshes and stores the new tokens), or use --code.
WARNING: --allow-refresh makes the probe refresh the token anyway and discard the result; if GOG rotates the
refresh token (it may), the stored one stops working and you must reconnect GOG in the Sync tab. Tokens are never
printed; --save writes responses with account ids removed. Exit code 1 on any FAIL.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from app import gog
from app.config import get_settings
from app.integrations import GOG_CLIENT_ID, gog_redirect_uri
from app.oauth import REFRESH_MARGIN
from app.util import parse_time

from .common import Checklist, Redactor, check_hosts, http, json_of, profile_credentials, shape


def _token_call(report: Checklist, params: dict[str, str], what: str) -> dict[str, Any] | None:
    """Try the token endpoint as the app does (GET with a query string). Only when GOG rejects the method itself
    (a 4xx like 404/405) is POST tried, to tell which works. Never after a 5xx or network error, and never for a
    refresh grant: a refresh that reached the server may already have rotated the token, so it is sent once."""
    refresh = params.get("grant_type") == "refresh_token"
    url = f"{get_settings().gog_auth_url}/token"
    base = {"client_id": GOG_CLIENT_ID, "client_secret": gog.CLIENT_SECRET, **params}
    results: dict[str, Any] = {}
    for method in ("GET", "POST"):
        response = http(method, url, **({"params": base} if method == "GET" else {"data": base}))
        body = json_of(response)
        results[method] = (response, body)
        if response is not None and response.status_code == 200 and isinstance(body, dict) and body.get("access_token"):
            where = "gog._token_request"
            if method == "GET":
                report.passed(f"{what}: GET with query parameters works", where, f"fields {', '.join(sorted(body))}")
            else:
                report.fail(
                    f"{what}: GET is rejected but POST works; _token_request must use POST",
                    where,
                    f"GET answered {_status(results['GET'][0])}",
                )
            return body
        if method == "GET" and (refresh or not _method_rejected(response, body)):
            break  # a rejected, failed or unanswered grant is not sent again: a code is single use
    response, body = results["GET"]
    report.fail(
        f"{what}: GOG rejected it",
        "gog._token_request",
        f"{_status(response)} {body.get('error', '') if isinstance(body, dict) else ''}".strip(),
    )
    return None


def _method_rejected(response, body: Any) -> bool:
    """A 4xx that says the GET form is not accepted, as opposed to the grant being refused or the server failing."""
    if response is None:
        return False
    if response.status_code in (404, 405, 415):
        return True
    return response.status_code == 400 and isinstance(body, dict) and body.get("error") == "invalid_request"


def _status(response) -> str:
    return f"HTTP {response.status_code}" if response is not None else "network error"


def run(creds: dict[str, Any], code: str | None, save: Path | None, allow_refresh: bool = False) -> int:
    redactor = Redactor(
        code, creds.get("access_token"), creds.get("refresh_token"), creds.get("user_id"), creds.get("username")
    )
    report = Checklist("GOG probe", redactor, save)
    token: str | None = None
    body: dict[str, Any] | None = None

    if code:
        body = _token_call(
            report,
            {"grant_type": "authorization_code", "code": code, "redirect_uri": gog_redirect_uri()},
            "code exchange",
        )
    else:
        from datetime import timedelta

        expires = parse_time(creds.get("access_expires_at"))
        if creds.get("access_token") and expires and expires - REFRESH_MARGIN > gog.utcnow():
            token = creds["access_token"]
            report.info(
                "saved access token is still valid; using it (no refresh)",
                "gog._access_token",
                f"valid for {int((expires - gog.utcnow()) / timedelta(minutes=1))} more min",
            )
        if token is None:
            if not creds.get("refresh_token"):
                report.fail(
                    "no saved GOG sign-in for this profile",
                    "gog._access_token",
                    "connect GOG in the Sync tab, or pass --code",
                )
                return report.finish()
            if not allow_refresh:
                report.info(
                    "saved access token has expired; not refreshing it (that could rotate away the saved sign-in)",
                    "gog._access_token",
                    "run a GOG sync in the app first, or use --code; --allow-refresh refreshes anyway and may "
                    "force you to reconnect GOG",
                )
                return report.finish()
            body = _token_call(
                report, {"grant_type": "refresh_token", "refresh_token": creds["refresh_token"]}, "token refresh"
            )
            if body and body.get("refresh_token") and body["refresh_token"] != creds["refresh_token"]:
                report.warn(
                    "GOG issued a NEW refresh token; the saved one may no longer work",
                    "gog._access_token",
                    "reconnect GOG in the Sync tab if the next sync says the sign-in expired "
                    "(the probe stored nothing)",
                )
            elif body:
                report.passed(
                    "refresh token was not rotated (the probe left the saved sign-in usable)", "gog._access_token"
                )
    if body:
        redactor.add(body.get("access_token"), body.get("refresh_token"), str(body.get("user_id") or ""))
        token = str(body["access_token"])
        missing = {"access_token", "expires_in", "refresh_token"} - set(body)
        (report.fail if missing else report.passed)(
            "token response fields",
            "gog._token_payload",
            ("missing " + ", ".join(sorted(missing)))
            if missing
            else f"expires_in {body.get('expires_in')}s, user_id {'present' if body.get('user_id') else 'absent'}",
        )
    if not token:
        return report.finish()

    headers = {"Authorization": f"Bearer {token}"}
    embed = get_settings().gog_embed_url

    # userData.json
    response = http("GET", f"{embed}/userData.json", headers=headers)
    data = json_of(response)
    where = "gog._fetch_username"
    if response is not None and response.status_code == 200 and isinstance(data, dict):
        redactor.add(
            str(data.get("username") or ""), str(data.get("userId") or ""), str(data.get("galaxyUserId") or "")
        )
        if data.get("username"):
            report.passed("userData.json has a username field", where, f"fields {', '.join(sorted(data))}")
        else:
            others = [k for k in data if "name" in k.casefold()]
            report.warn(
                "userData.json has no `username`; the Sync tab shows no account name",
                where,
                f"name-like fields: {', '.join(others) or 'none'}",
            )
        report.keep("userData", data)
    else:
        report.warn("userData.json unavailable (the account name is best effort)", where, _status(response))

    # first page
    where = "gog.fetch_owned"
    url = f"{embed}/account/getFilteredProducts"
    response = http("GET", url, params={"mediaType": 1, "page": 1}, headers=headers)
    page = json_of(response)
    if (
        response is None
        or response.status_code != 200
        or not isinstance(page, dict)
        or not isinstance(page.get("products"), list)
    ):
        report.fail("getFilteredProducts page 1", where, f"{_status(response)}, {shape(page)}")
        return report.finish()
    products = page["products"]
    top = {k: type(v).__name__ for k, v in page.items() if k != "products"}
    needed = {"totalPages", "totalProducts"} - set(page)
    (report.fail if needed else report.passed)(
        "page 1: products, totalPages, totalProducts",
        where,
        ("missing " + ", ".join(sorted(needed))) if needed else f"page fields {top}",
    )
    fields = sorted({k for p in products for k in p})
    missing = {"id", "title", "image", "isGame"} - set(fields)
    (report.fail if missing else report.passed)(
        "product fields id/title/image/isGame",
        where,
        ("missing " + ", ".join(sorted(missing)))
        if missing
        else f"{len(products)} products, fields {', '.join(fields)}",
    )
    report.keep("filtered_products_page1", products)

    # all pages
    try:
        owned, reported = gog.fetch_owned(token)
    except gog.GOGError as exc:
        report.fail("all pages add up to totalProducts", where, exc)
        return report.finish()
    report.passed(
        "all pages add up to totalProducts",
        where,
        f"{len(owned)} unique products, GOG reported {reported}, {page.get('totalPages')} page(s)",
    )

    # isGame / DLC / hidden
    values: dict[str, int] = {}
    for item in owned:
        key = repr(item["isGame"]) if "isGame" in item else "(absent)"
        values[key] = values.get(key, 0) + 1
    movies = sum(1 for p in owned if p.get("isMovie"))
    non_game = [p for p in owned if not gog._is_game(p)]
    report.info(
        "isGame values across the library",
        "gog._is_game",
        ", ".join(f"{k}: {v}" for k, v in sorted(values.items())) + f"; isMovie true: {movies}",
    )
    if set(values) - {"True", "False", "(absent)"}:
        report.warn("isGame has values other than true/false", "gog._is_game", ", ".join(sorted(values)))
    if non_game:
        report.info(
            "sample of items classed 'other' (isGame false or movie); check they are not real games",
            "gog._is_game",
            "; ".join(str(p.get("title")) for p in non_game[:5]),
        )
    dlc_like = [
        p for p in owned if any(w in str(p.get("title")).casefold() for w in ("soundtrack", " dlc", "expansion"))
    ]
    if dlc_like:
        flags = {repr(p.get("isGame")) for p in dlc_like}
        report.info(
            "DLC-like titles appear in the list",
            "gog._store_rows / igdb is_dlc",
            f"{len(dlc_like)} found, isGame values {', '.join(sorted(flags))}; "
            "DLC is also detected via IGDB after matching",
        )
    hidden = sorted({k for p in owned for k in p if "hidden" in k.casefold()})
    if hidden:
        count = sum(1 for p in owned if any(p.get(k) for k in hidden))
        report.info(
            "hidden flag present on products (the app does not read it)",
            "gog._store_rows",
            f"{', '.join(hidden)}: {count} truthy",
        )
    else:
        report.info("no hidden flag field on products (hidden games, if any, are not marked)", "gog._store_rows")

    # image suffix
    where = "gog._image_url"
    sample = next((p for p in owned if p.get("image")), None)
    if sample is None:
        report.warn("no product has an image to check", where)
    else:
        image = gog._image_url(sample) or ""
        base = str(sample["image"])
        report.info("image base as listed", where, "protocol-relative" if base.startswith("//") else base[:12])
        result = http("HEAD", image, follow_redirects=True)
        kind = result.headers.get("content-type", "") if result is not None else ""
        if result is not None and result.status_code == 200 and kind.startswith("image/"):
            report.passed("image URL with the _product_card_v2_thumbnail_271.jpg suffix resolves", where, kind)
        else:
            report.fail(
                "image URL with the suffix does not resolve to an image", where, f"{_status(result)} {kind}".strip()
            )
        check_hosts(
            report,
            [gog._image_url(p) or "" for p in owned if p.get("image")],
            "main._SECURITY_HEADERS img-src",
            "GOG covers",
        )
    return report.finish()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", type=int, help="use the sign-in saved for this profile (read only)")
    parser.add_argument("--code", help="a fresh GOG login code or redirect URL, to test the code exchange")
    parser.add_argument(
        "--allow-refresh",
        action="store_true",
        help="WARNING: refresh an expired saved token and discard the result; GOG may rotate the refresh token, "
        "which would make the saved sign-in stop working (you would reconnect GOG)",
    )
    parser.add_argument("--save", type=Path, help="write responses with account ids removed to this folder")
    args = parser.parse_args(argv)
    if bool(args.profile) == bool(args.code):
        print("Error: give exactly one of --profile ID or --code CODE", file=sys.stderr)
        return 2
    creds: dict[str, Any] = {}
    code = None
    if args.code:
        try:
            code = gog.parse_code(args.code)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    else:
        try:
            creds = profile_credentials(args.profile, "gog")
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
    return run(creds, code, args.save, args.allow_refresh)


if __name__ == "__main__":
    sys.exit(main())
