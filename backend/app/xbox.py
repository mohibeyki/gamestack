"""Xbox sign-in and library through Xbox Live (the web APIs that xbox-webapi-python and Home Assistant use).

The user signs in at Microsoft with an Azure app that the server owner registered (XBOX_CLIENT_ID and
XBOX_CLIENT_SECRET). The Microsoft access token becomes an Xbox user token and then an XSTS token, which carries
the xuid, the gamertag and the user hash for the `XBL3.0 x={uhs};{token}` header. Microsoft rotates the refresh
token on every refresh, so the newest one is always stored.

Title history (titlehub) lists the titles the account has played, with achievement progress and images. There is no
owned-library endpoint, so a title exists once it has been played. Achievements come from achievements.xboxlive.com
(Xbox One and Series titles, and Xbox 360 titles through the older endpoint) and playtime from the MinutesPlayed
stat of userstats.xboxlive.com.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import timedelta
from operator import itemgetter
from typing import Any
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import activity, ephemeral
from .achievements import all_earned, replace_achievements
from .config import get_settings
from .igdb import XBOX_PLATFORM_IDS, IGDBError
from .integrations import credentials_for, xbox_status
from .matching import match_titles_phase
from .models import PlaytimeSnapshot, XboxLibraryItem, utcnow
from .oauth import access_token
from .runs import (
    Phase,
    StepContext,
    SyncSpec,
    among,
    count_rows_phase,
    keyset_order,
    progress_stage,
    unmatched_games,
)
from .util import https_url, parse_time, pkce_challenge

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://login.live.com/oauth20_authorize.srf"
TOKEN_URL = "https://login.live.com/oauth20_token.srf"
SCOPE = "Xboxlive.signin Xboxlive.offline_access"
USER_AUTH_URL = "https://user.auth.xboxlive.com/user/authenticate"
XSTS_URL = "https://xsts.auth.xboxlive.com/xsts/authorize"
TITLEHUB_URL = "https://titlehub.xboxlive.com"
ACHIEVEMENTS_URL = "https://achievements.xboxlive.com"
USERSTATS_URL = "https://userstats.xboxlive.com"

DECORATIONS = "achievement,image,scid"
HISTORY_LIMIT = 999
ACHIEVEMENT_PAGE = 200
MAX_ACHIEVEMENT_PAGES = 10
ONE_CONTRACT = "4"
LEGACY_CONTRACT = "3"
LEGACY_DEVICES = {"Xbox360"}
LEGACY_SOURCE_VERSION = 1
ONE_SOURCE_VERSION = 2

EXPIRED = "Microsoft rejected the stored Xbox sign-in; connect Xbox again"
XSTS_ERRORS = {
    2148916233: "This Microsoft account has no Xbox profile. Create a gamertag at xbox.com, then try again",
    2148916235: "Xbox Live is not available in the country of this Microsoft account",
    2148916236: "This Microsoft account needs adult verification before Xbox Live works. Finish it at xbox.com",
    2148916237: "This Microsoft account needs age verification before Xbox Live works. Finish it at xbox.com",
    2148916238: "This is a child account. Add it to a Microsoft family and let an adult allow Xbox Live",
}
XSTS_REASONS = {
    2148916233: "xbox_no_profile",
    2148916235: "xbox_no_region",
    2148916236: "xbox_adult_verification",
    2148916237: "xbox_adult_verification",
    2148916238: "xbox_child_account",
}


class XboxError(RuntimeError):
    """A message that is safe to show to the user. `reason` is a short code the sign-in page can explain."""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason


class XboxAuthError(XboxError):
    """Microsoft rejected the stored refresh token itself, as opposed to a transient failure."""


class XboxRateLimited(XboxError):
    """Xbox Live answered HTTP 429."""


class XboxHttpError(XboxError):
    """Xbox Live answered an HTTP status other than 200 and 429."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status

    @property
    def is_final(self) -> bool:
        return 400 <= self.status < 500 and self.status != 401


DEFAULT_SESSION_SECONDS = 900
SESSION_MARGIN_SECONDS = 300


@dataclass(frozen=True)
class XboxSession:
    xuid: str
    gamertag: str
    user_hash: str
    token: str
    valid_seconds: float = DEFAULT_SESSION_SECONDS

    @property
    def authorization(self) -> str:
        return f"XBL3.0 x={self.user_hash};{self.token}"


def is_configured() -> bool:
    settings = get_settings()
    return bool(settings.xbox_client_id and settings.xbox_client_secret)


def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=45, **kwargs)
    except httpx.HTTPError as exc:
        raise XboxError("Could not reach Xbox") from exc


def _json(response: httpx.Response, what: str) -> Any:
    if response.status_code == 429:
        raise XboxRateLimited(f"{what} was rate limited by Xbox Live")
    if response.status_code != 200:
        raise XboxHttpError(f"{what} returned HTTP {response.status_code}", response.status_code)
    try:
        return response.json()
    except ValueError as exc:
        raise XboxError(f"{what} returned invalid JSON") from exc


# ---------------------------------------------------------------------------------------------------
# sign-in


def login_url(redirect_uri: str, state: str, verifier: str, native: bool = False) -> str:
    query = {
        "client_id": get_settings().xbox_client_id,
        "response_type": "code",
        **({"prompt": "select_account"} if native else {"approval_prompt": "auto"}),
        "scope": SCOPE,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _token_request(data: dict[str, str]) -> dict[str, Any]:
    settings = get_settings()
    response = _request(
        "POST",
        TOKEN_URL,
        data={**data, "client_id": settings.xbox_client_id, "client_secret": settings.xbox_client_secret},
    )
    if response.status_code in (400, 401):
        try:
            rejected = response.json().get("error") == "invalid_grant"
        except (ValueError, AttributeError):
            rejected = False
        if rejected:
            raise XboxAuthError(EXPIRED)
    body = _json(response, "Microsoft sign-in")
    if not isinstance(body, dict):
        raise XboxError("Microsoft returned an unexpected sign-in response")
    return body


def token_payload(body: dict[str, Any]) -> dict[str, Any]:
    """The values to store from a token answer: the access token with its expiry, and the refresh token."""
    try:
        return {
            "access_token": str(body["access_token"]),
            "access_expires_at": (utcnow() + timedelta(seconds=int(body["expires_in"]))).isoformat(),
            "refresh_token": str(body["refresh_token"]),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise XboxError("Microsoft returned an unexpected sign-in response") from exc


def exchange_code(code: str, redirect_uri: str, verifier: str) -> dict[str, Any]:
    return token_payload(
        _token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "scope": SCOPE,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            }
        )
    )


def refresh_tokens(refresh_token: str) -> dict[str, Any]:
    body = _token_request({"grant_type": "refresh_token", "scope": SCOPE, "refresh_token": refresh_token})
    return token_payload({**body, "refresh_token": body.get("refresh_token") or refresh_token})


def xbox_session(access_token: str) -> XboxSession:
    """Trade a Microsoft access token for the Xbox identity (user token, then XSTS)."""
    headers = {"x-xbl-contract-version": "1"}
    user = _json(
        _request(
            "POST",
            USER_AUTH_URL,
            headers=headers,
            json={
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType": "JWT",
                "Properties": {
                    "AuthMethod": "RPS",
                    "SiteName": "user.auth.xboxlive.com",
                    "RpsTicket": f"d={access_token}",
                },
            },
        ),
        "Xbox user token request",
    )
    response = _request(
        "POST",
        XSTS_URL,
        headers=headers,
        json={
            "RelyingParty": "http://xboxlive.com",
            "TokenType": "JWT",
            "Properties": {"UserTokens": [user.get("Token")], "SandboxId": "RETAIL"},
        },
    )
    if response.status_code == 401:
        try:
            code = response.json().get("XErr")
        except (ValueError, AttributeError):
            code = None
        raise XboxError(
            XSTS_ERRORS.get(code, "Xbox Live refused this Microsoft account"), XSTS_REASONS.get(code, "xbox_error")
        )
    body = _json(response, "Xbox authorization")
    try:
        claims = body["DisplayClaims"]["xui"][0]
        expires_at = parse_time(body.get("NotAfter"))
        valid_seconds = (expires_at - utcnow()).total_seconds() if expires_at else DEFAULT_SESSION_SECONDS
        return XboxSession(
            str(claims["xid"]), str(claims["gtg"]), str(claims["uhs"]), str(body["Token"]), valid_seconds
        )
    except (KeyError, IndexError, TypeError) as exc:
        raise XboxError("Xbox returned an unexpected authorization response") from exc


# ---------------------------------------------------------------------------------------------------
# library


def api_get(session: XboxSession, url: str, contract: str, what: str, **params: Any) -> Any:
    headers = {"Authorization": session.authorization, "x-xbl-contract-version": contract, "Accept-Language": "en-US"}
    return _json(_request("GET", url, params=params, headers=headers), what)


def fetch_title_history(session: XboxSession, decorations: str = DECORATIONS) -> list[dict[str, Any]]:
    """Every title the account has played (titlehub), newest first, with the requested decorations."""
    body = api_get(
        session,
        f"{TITLEHUB_URL}/users/xuid({session.xuid})/titles/titlehistory/decoration/{decorations}",
        "2",
        "Xbox title history",
        maxItems=HISTORY_LIMIT,
    )
    titles = [t for t in (body.get("titles") or []) if isinstance(t, dict) and t.get("titleId")]
    if len(titles) >= HISTORY_LIMIT:
        logger.warning("Xbox title history was cut at %s titles", HISTORY_LIMIT)
    return titles


def is_legacy(title: dict[str, Any]) -> bool:
    source_version = (title.get("achievement") or {}).get("sourceVersion")
    if source_version in (LEGACY_SOURCE_VERSION, ONE_SOURCE_VERSION):
        return source_version == LEGACY_SOURCE_VERSION
    devices = set(title.get("devices") or [])
    return bool(devices) and devices <= LEGACY_DEVICES


def fetch_achievements(session: XboxSession, title_id: str, legacy: bool) -> list[dict[str, Any]]:
    """Every achievement of a title with this account's progress, as the dicts `replace_achievements` takes."""
    path, contract, read = (
        ("titleachievements", LEGACY_CONTRACT, _legacy_item) if legacy else ("achievements", ONE_CONTRACT, _one_item)
    )
    url = f"{ACHIEVEMENTS_URL}/users/xuid({session.xuid})/{path}"
    items: list[dict[str, Any]] = []
    token = ""
    for _ in range(MAX_ACHIEVEMENT_PAGES):
        params: dict[str, Any] = {"titleId": title_id, "maxItems": ACHIEVEMENT_PAGE}
        if token:
            params["continuationToken"] = token
        body = api_get(session, url, contract, "Xbox achievements", **params)
        items += [read(raw) for raw in body.get("achievements") or [] if isinstance(raw, dict)]
        token = (body.get("pagingInfo") or {}).get("continuationToken") or ""
        if not token:
            break
    return items


def _percent(raw: dict[str, Any]) -> float | None:
    value = (raw.get("rarity") or {}).get("currentPercentage")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(raw: dict[str, Any], earned: bool) -> str | None:
    unlocked, locked = raw.get("description"), raw.get("lockedDescription")
    return (unlocked or locked if earned else locked or unlocked) or None


def _one_item(raw: dict[str, Any]) -> dict[str, Any]:
    earned = raw.get("progressState") == "Achieved"
    icon = next((m.get("url") for m in raw.get("mediaAssets") or [] if m.get("type") == "Icon"), None)
    return {
        "achievement_id": raw.get("id"),
        "name": raw.get("name"),
        "description": _text(raw, earned),
        "icon_url": icon,
        "hidden": bool(raw.get("isSecret")),
        "earned": earned,
        "earned_at": parse_time((raw.get("progression") or {}).get("timeUnlocked")) if earned else None,
        "rarity": _percent(raw),
    }


def _legacy_item(raw: dict[str, Any]) -> dict[str, Any]:
    earned = bool(raw.get("unlocked"))
    return {
        "achievement_id": raw.get("id"),
        "name": raw.get("name"),
        "description": _text(raw, earned),
        "icon_url": None,
        "hidden": bool(raw.get("isSecret")),
        "earned": earned,
        "earned_at": parse_time(raw.get("timeUnlocked")) if earned else None,
        "rarity": _percent(raw),
    }


def fetch_minutes_played(session: XboxSession, scid: str) -> int | None:
    """The MinutesPlayed stat of a title; None when the title does not record playtime."""
    body = api_get(
        session,
        f"{USERSTATS_URL}/users/xuid({session.xuid})/scids/{scid}/stats/MinutesPlayed",
        "2",
        "Xbox playtime",
    )
    for collection in body.get("statlistscollection") or []:
        for stat in collection.get("stats") or []:
            if stat.get("name") == "MinutesPlayed":
                try:
                    return int(stat["value"])
                except (KeyError, TypeError, ValueError):
                    return None
    return None


# ---------------------------------------------------------------------------------------------------
# library sync
#
# Title history lists the titles the account has played and has no owned list. A title's achievements and playtime
# are read again only when its last played time or achievement progress changed (`raw_data["latest"]` against
# `raw_data["read"]`), and at most DETAIL_LIMIT titles per sync, newest first, so a big library is read over a few
# syncs and stays inside Xbox Live's rate limits.

DETAIL_LIMIT = 100
MAX_FAILURES_IN_A_ROW = 3
CONSOLE_PLATFORMS = [XBOX_PLATFORM_IDS[name] for name in ("Xbox360", "XboxOne", "XboxSeries")]
NO_DATA_NOTE = "no played titles yet: Xbox lists a title once it has been played"


def _session(db: Session, profile_id: int) -> XboxSession:
    """The Xbox identity for the profile, refreshing the Microsoft tokens when needed. A rejected refresh token is
    remembered, so the UI asks to reconnect and the automatic sync stops trying."""
    creds = credentials_for(db, profile_id, "xbox")
    if not xbox_status(creds)["configured"]:
        raise XboxError("Connect Xbox first")
    key = _session_key(profile_id)
    cached = ephemeral.peek(key)
    if cached:
        return XboxSession(**cached[0])
    session = xbox_session(
        access_token(
            db, profile_id, "xbox", creds, lambda stored: refresh_tokens(stored["refresh_token"]), XboxAuthError
        )
    )
    cache_seconds = session.valid_seconds - SESSION_MARGIN_SECONDS
    if cache_seconds > 0:
        ephemeral.put(key, asdict(session), cache_seconds)
    return session


def _session_key(profile_id: int) -> str:
    return ephemeral.key_for("xbox-session", str(profile_id))


def _sign_in_again(db: Session, profile_id: int) -> XboxSession:
    ephemeral.take(_session_key(profile_id))
    return _session(db, profile_id)


def _offers_achievements(title: dict[str, Any]) -> bool:
    progress = title.get("achievement")
    return title.get("type") == "Game" and (
        progress is None or bool(progress.get("totalGamerscore") or progress.get("totalAchievements"))
    )


def _marker(title: dict[str, Any]) -> str:
    progress = title.get("achievement") or {}
    played = (title.get("titleHistory") or {}).get("lastTimePlayed")
    return f"{played}|{progress.get('currentAchievements')}|{progress.get('currentGamerscore')}"


def _store_rows(db: Session, profile_id: int, titles: list[dict[str, Any]]) -> list[XboxLibraryItem]:
    now = utcnow()
    rows = []
    has_history = (
        db.scalar(
            select(PlaytimeSnapshot.id)
            .where(PlaytimeSnapshot.profile_id == profile_id, PlaytimeSnapshot.store == "xbox")
            .limit(1)
        )
        is not None
    )
    for title in titles:
        title_id = str(title["titleId"])[:64]
        row = db.get(XboxLibraryItem, (profile_id, title_id))
        if row is None:
            row = XboxLibraryItem(
                profile_id=profile_id,
                title_id=title_id,
                source_title=title_id,
                app_type="game" if title.get("type") == "Game" else "other",
                first_seen_at=now,
            )
            db.add(row)
            row.raw_data = {"starts_from_zero": has_history}
        previous = row.raw_data or {}
        marker = _marker(title)
        row.source_title = str(title.get("name") or title_id)[:500]
        row.last_played_at = parse_time((title.get("titleHistory") or {}).get("lastTimePlayed"))
        row.image_url = https_url(title.get("displayImage")) or row.image_url
        row.raw_data = {
            **previous,
            "scid": title.get("serviceConfigId"),
            "devices": title.get("devices") or [],
            "legacy": is_legacy(title),
            "offers_achievements": _offers_achievements(title),
            "latest": marker,
            "failed": bool(previous.get("failed")) and previous.get("latest") == marker,
        }
        row.last_seen_at = now
        rows.append(row)
    db.flush()
    return rows


def _read_title(db: Session, profile_id: int, session: XboxSession, row: XboxLibraryItem) -> bool:
    """Read the playtime and achievements of one title. Returns False when Xbox refused its achievements for good."""
    raw = dict(row.raw_data or {})
    complete = True
    refused = False
    if raw.get("scid"):
        try:
            row.playtime_forever = fetch_minutes_played(session, raw["scid"])
        except XboxRateLimited:
            raise
        except XboxError as exc:
            logger.warning("Xbox playtime of title %s skipped: %s", row.title_id, exc)
            complete = isinstance(exc, XboxHttpError) and exc.is_final
    if raw.get("offers_achievements"):
        try:
            items = fetch_achievements(session, row.title_id, bool(raw.get("legacy")))
        except XboxHttpError as exc:
            if not exc.is_final:
                raise
            logger.warning("Xbox achievements of title %s refused: %s", row.title_id, exc)
            refused = True
        else:
            if items or not row.achievements_total:
                replace_achievements(db, profile_id, "xbox", row.title_id, row.title_id, items)
                earned = [item for item in items if item["earned"]]
                row.achievements_total = len(items)
                row.achievements_earned = len(earned)
                row.last_achievement_at = max((item["earned_at"] for item in earned if item["earned_at"]), default=None)
            else:
                complete = False
    raw["failed"] = refused or not complete
    if complete:
        raw["read"] = raw["latest"]
    row.raw_data = raw
    return not refused


def _record_failure(db: Session, row: XboxLibraryItem, exc: XboxError) -> None:
    """Remember that the title failed, so it waits behind the others. A final answer from Xbox also ends its turn."""
    raw = dict(row.raw_data or {})
    raw["failed"] = True
    if isinstance(exc, XboxHttpError) and exc.is_final:
        raw["read"] = raw["latest"]
    row.raw_data = raw
    db.commit()


def _present_rows(ctx: StepContext) -> list[XboxLibraryItem]:
    return list(
        ctx.db.scalars(
            select(XboxLibraryItem)
            .where(XboxLibraryItem.profile_id == ctx.profile_id, among(XboxLibraryItem.title_id, ctx.data["present"]))
            .order_by(keyset_order(XboxLibraryItem.title_id))
        )
    )


def _plan_reads(ctx: StepContext) -> list[list[Any]]:
    """The titles to read this sync as [position, title_id], in the order they are read: newest first, failed last."""
    due = [
        row
        for row in _present_rows(ctx)
        if row.app_type != "other" and row.raw_data.get("read") != row.raw_data.get("latest")
    ]
    due.sort(key=lambda row: row.last_played_at or utcnow(), reverse=True)
    due.sort(key=lambda row: bool(row.raw_data.get("failed")))
    return [[position, row.title_id] for position, row in enumerate(due[:DETAIL_LIMIT])]


def _is_unauthorized(exc: XboxError) -> bool:
    return isinstance(exc, XboxHttpError) and exc.status == 401


def _read_one(ctx: StepContext, session: XboxSession, row: XboxLibraryItem, retry_unauthorized: bool = True) -> bool:
    """Read one title and count it. Returns True when the reading must end for this sync. A 401 is raised once, so
    the caller can sign in again."""
    try:
        read_fully = _read_title(ctx.db, ctx.profile_id, session, row)
    except XboxError as exc:
        ctx.db.rollback()
        if retry_unauthorized and _is_unauthorized(exc):
            raise
        ctx.counts["achievements_failed"] += 1
        logger.warning("Xbox title %s skipped: %s", row.title_id, exc)
        if isinstance(exc, XboxRateLimited):
            ctx.skipped.append({"source": "title details", "error": str(exc)})
            return True
        _record_failure(ctx.db, row, exc)
        if isinstance(exc, XboxHttpError) and exc.is_final:
            return False
        ctx.data["failures"] = ctx.data.get("failures", 0) + 1
        if ctx.data["failures"] >= MAX_FAILURES_IN_A_ROW:
            ctx.skipped.append({"source": "title details", "error": str(exc)})
            return True
        return False
    ctx.data["failures"] = 0
    ctx.counts["achievements_checked" if read_fully else "achievements_failed"] += 1
    ctx.db.commit()
    return False


def _read_titles(ctx: StepContext) -> bool:
    if "todo" not in ctx.data:
        ctx.data["todo"] = _plan_reads(ctx)
    if ctx.data["todo"]:
        session = _session(ctx.db, ctx.profile_id)
        for _, title_id in ctx.each(ctx.data["todo"], itemgetter(0)):
            row = ctx.db.get(XboxLibraryItem, (ctx.profile_id, title_id))
            try:
                stop = _read_one(ctx, session, row)
            except XboxHttpError:
                session = _sign_in_again(ctx.db, ctx.profile_id)
                stop = _read_one(ctx, session, row, retry_unauthorized=False)
            if stop:
                break
    if ctx.out_of_time:
        return False
    del ctx.data["todo"]
    ctx.data.pop("failures", None)
    return True


def igdb_platforms(row: XboxLibraryItem) -> list[int]:
    ids = [XBOX_PLATFORM_IDS[d] for d in (row.raw_data or {}).get("devices") or [] if d in XBOX_PLATFORM_IDS]
    return ids or CONSOLE_PLATFORMS


def _fetch_library(ctx: StepContext) -> bool:
    session = _session(ctx.db, ctx.profile_id)
    try:
        history = fetch_title_history(session)
    except XboxHttpError as exc:
        if not _is_unauthorized(exc):
            raise
        history = fetch_title_history(_sign_in_again(ctx.db, ctx.profile_id))
    progress_stage("Saving title history")
    rows = _store_rows(ctx.db, ctx.profile_id, history)
    ctx.db.commit()
    ctx.data["present"] = sorted(row.title_id for row in rows)
    ctx.counts["xbox_items"] = len(rows)
    ctx.counts["already_matched"] = sum(1 for row in rows if row.igdb_id is not None)
    if not rows:
        ctx.counts["note"] = NO_DATA_NOTE
    return True


def _record_playtime(ctx: StepContext) -> bool:
    progress_stage("Saving playtime")
    rows = _present_rows(ctx)
    activity.record_snapshots(
        ctx.db,
        ctx.profile_id,
        "xbox",
        [(row.title_id, row.igdb_id, row.playtime_forever) for row in rows],
        utcnow(),
        {row.title_id for row in rows if row.raw_data.get("starts_from_zero")},
    )
    for row in rows:
        if row.playtime_forever is not None:
            row.raw_data = {**row.raw_data, "starts_from_zero": False}
    ctx.db.commit()
    return True


SYNC = SyncSpec(
    count_keys=(
        "xbox_items",
        "already_matched",
        "matched_by_platform_search",
        "matched_by_title",
        "igdb_lookup_errors",
        "unmatched",
        "achievements_checked",
        "achievements_failed",
    ),
    user_errors=(IGDBError, XboxError),
    phases=(
        Phase("fetch", "Reading title history", _fetch_library),
        Phase("read_titles", "Reading achievements and playtime", _read_titles),
        Phase("playtime", "Recording playtime", _record_playtime),
        match_titles_phase(
            XboxLibraryItem,
            "title_id",
            lambda row: "completed" if all_earned(row) else "owned",
            platforms=igdb_platforms,
        ),
        count_rows_phase(XboxLibraryItem, {"unmatched": unmatched_games(XboxLibraryItem)}),
    ),
)
