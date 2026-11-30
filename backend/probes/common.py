"""Shared pieces of the live API probes: a PASS/WARN/FAIL checklist,
redaction of secrets and account ids, and the Content-Security-Policy image-host check.

A probe never stores anything: credentials are read from a profile or the environment, tokens live in memory.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

# Keys whose values identify an account or are secrets; removed from saved samples.
PRIVATE_KEYS = {
    "accountid", "onlineid", "npid", "accountuuid", "steamid", "steam_id", "user_id", "userid", "username",
    "avatar", "avatarfull", "personaname", "profileurl", "access_token", "refresh_token", "session_id",
    "client_secret", "key", "email", "galaxyuserid", "galaxy_user_id", "deviceid", "playerid", "nickname",
    "nintendoaccountid", "nsaid", "xuid", "xid", "uhs", "gtg", "gamertag", "moderngamertag", "token",
}  # fmt: skip


class Redactor:
    """Removes known secret strings (keys, tokens, account ids) and private fields from anything shown or saved."""

    def __init__(self, *secrets: str | None):
        self.secrets = sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True)

    def add(self, *secrets: str | None) -> None:
        self.__init__(*self.secrets, *secrets)

    def text(self, value: Any) -> str:
        out = str(value)
        for secret in self.secrets:
            out = out.replace(secret, "<removed>")
        return out

    def data(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {k: ("<removed>" if str(k).casefold() in PRIVATE_KEYS else self.data(v)) for k, v in value.items()}
        if isinstance(value, list):
            return [self.data(v) for v in value]
        if isinstance(value, str):
            return self.text(value)
        return value


class Checklist:
    """Collects PASS/WARN/FAIL lines. FAIL makes the exit code non-zero; WARN and INFO do not."""

    def __init__(self, title: str, redactor: Redactor, save: Path | None = None):
        self.title, self.redactor, self.save = title, redactor, save
        self.counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "INFO": 0}
        self.lines: list[tuple[str, str]] = []
        print(title)

    def add(self, status: str, label: str, where: str = "", detail: Any = "") -> None:
        self.counts[status] += 1
        text = f"  {status:<4}  {label}"
        if where:
            text += f"  [{where}]"
        if detail:
            text += f": {self.redactor.text(detail)}"
        self.lines.append((status, text))
        print(text)

    def passed(self, label: str, where: str = "", detail: Any = "") -> None:
        self.add("PASS", label, where, detail)

    def warn(self, label: str, where: str = "", detail: Any = "") -> None:
        self.add("WARN", label, where, detail)

    def fail(self, label: str, where: str = "", detail: Any = "") -> None:
        self.add("FAIL", label, where, detail)

    def info(self, label: str, where: str = "", detail: Any = "") -> None:
        self.add("INFO", label, where, detail)

    def keep(self, name: str, data: Any, limit: int = 20) -> None:
        if self.save is None or data is None:
            return
        self.save.mkdir(parents=True, exist_ok=True)
        sample = data[:limit] if isinstance(data, list) else data
        (self.save / f"{name}.json").write_text(json.dumps(self.redactor.data(sample), indent=2, default=str))

    def finish(self) -> int:
        c = self.counts
        print(f"\n{c['PASS']} passed, {c['WARN']} warning(s), {c['FAIL']} failed.")
        if self.save:
            print(f"Samples written to {self.save} (account ids removed). Review them before committing.")
        return 1 if c["FAIL"] else 0


def step(
    report: Checklist,
    name: str,
    action: Callable[[], Any],
    expected: type[Exception],
    describe: Callable[[Any], str] = lambda _: "",
) -> Any:
    """Run one probe step: PASS with a description of the result, or FAIL with the error. Returns the result.
    `expected` is the store client's own error type, whose message is safe to show."""
    try:
        result = action()
    except expected as exc:
        report.fail(name, detail=exc)
        return None
    except Exception as exc:  # report anything, this is a diagnostic tool
        report.fail(name, detail=f"unexpected {type(exc).__name__}: {exc}")
        return None
    report.passed(name, detail=describe(result))
    return result


def field_names(rows: list[Any]) -> str:
    return ", ".join(sorted({key for row in rows if isinstance(row, dict) for key in row})) or "none"


def http(method: str, url: str, **kwargs: Any) -> httpx.Response | None:
    """One request; None when the network fails. Callers decide what a status means."""
    try:
        return httpx.request(method, url, timeout=45, **kwargs)
    except httpx.HTTPError:
        return None


def json_of(response: httpx.Response | None) -> Any:
    try:
        return response.json() if response is not None else None
    except ValueError:
        return None


def shape(value: Any, depth: int = 3) -> Any:
    """The structure of a response with the values dropped, to print what Steam/GOG/IGDB actually returned."""
    if isinstance(value, dict):
        return {k: shape(v, depth - 1) if depth > 0 else "..." for k, v in list(value.items())[:25]}
    if isinstance(value, list):
        return [shape(value[0], depth - 1)] if value and depth > 0 else (["..."] if value else [])
    return type(value).__name__


# ------------------------------------------------------------------------------------------------
# Content-Security-Policy


def csp_img_sources() -> list[str]:
    """The img-src entries of the CSP the app sends (imported from main, so the check cannot drift)."""
    from app.main import _SECURITY_HEADERS

    for directive in _SECURITY_HEADERS["Content-Security-Policy"].split(";"):
        parts = directive.split()
        if parts and parts[0] == "img-src":
            return parts[1:]
    return []


def host_allowed(url: str, sources: list[str] | None = None) -> bool:
    """Would the browser load this image URL under the app's img-src?"""
    sources = csp_img_sources() if sources is None else sources
    parsed = urlparse(url)
    host = (parsed.hostname or "").casefold()
    if parsed.scheme != "https" or not host:
        return False
    for source in sources:
        if source.startswith("'") or source.endswith(":"):
            continue
        pattern = urlparse(source if "://" in source else f"https://{source}").hostname or ""
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]) and host != pattern[2:]:
                return True
        elif host == pattern.casefold():
            return True
    return False


def check_hosts(report: Checklist, urls: list[str], where: str, what: str) -> None:
    """PASS when every image host in `urls` is allowed by the CSP, else FAIL naming the hosts (hosts are public)."""
    hosts = sorted({urlparse(u).hostname or "?" for u in urls if u})
    if not hosts:
        report.warn(f"{what}: no image URLs to check against the CSP", where)
        return
    sources = csp_img_sources()
    blocked = [h for h in hosts if not host_allowed(f"https://{h}/", sources)]
    insecure = [u for u in urls if u and not str(u).startswith("https://")]
    if blocked:
        report.fail(f"{what}: image host(s) not allowed by the CSP img-src", where, ", ".join(blocked))
    elif insecure:
        report.warn(
            f"{what}: some image URLs are not https and would be blocked", where, f"{len(insecure)} of {len(urls)}"
        )
    else:
        report.passed(f"{what}: image hosts allowed by the CSP", where, ", ".join(hosts))


def profile_credentials(profile_id: int, platform: str) -> dict[str, Any]:
    """A profile's saved credentials, read only (nothing is written back). Raises ValueError with a readable reason."""
    from sqlalchemy.exc import OperationalError

    from app.database import SessionLocal
    from app.import_csv import CSVImportError, find_profile
    from app.integrations import credentials_for

    try:
        with SessionLocal() as db:
            profile = find_profile(db, profile_id)
            return dict(credentials_for(db, profile.id, platform))
    except CSVImportError as exc:
        raise ValueError(str(exc)) from exc
    except OperationalError as exc:
        raise ValueError(f"the database is not ready ({exc.orig}); run `just migrate` first") from exc
