"""PlayStation Network library sync (unofficial API; the same flow the psn-api / PSNAWP libraries use).

The user supplies an NPSSO token once. It is exchanged for an access/refresh token pair and then thrown
away: only the tokens are stored (encrypted). Refresh tokens last about two months, after which the
user has to reconnect.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .board import ensure_card, is_dlc, link_dlc_parent
from .config import get_settings
from .igdb import IGDBError
from .integrations import credentials_for, psn_status, save_credentials
from .models import IGDBGame, PSNLibraryItem, SyncRun, utcnow
from .steam import match_exact_title

logger = logging.getLogger(__name__)

CLIENT_ID = "09515159-7237-4370-9b40-3806e67c0891"
REDIRECT_URI = "com.scee.psxandroid.scecompcall://redirect"
SCOPE = "psn:mobile.v2.core psn:clientapp"
BASIC_AUTH = "Basic MDk1MTUxNTktNzIzNy00MzcwLTliNDAtMzgwNmU2N2MwODkxOnVjUGprYTV0bnRCMktxc1A="
CATEGORIES = "ps4_game,ps5_native_game"
PAGE_SIZE = 200
MAX_PAGES = 100
REFRESH_MARGIN = timedelta(seconds=60)
PLATFORM_BY_CATEGORY = {"ps4_game": "PS4", "ps5_native_game": "PS5"}
EXPIRED = "Your PlayStation sign-in has expired. Reconnect PlayStation in the Sync tab."


class PSNError(RuntimeError):
    """A message that is safe to show to the user."""


# ---------------------------------------------------------------------------------------------------
# input parsing


_NPSSO = re.compile(r"[A-Za-z0-9]{40,128}")


def parse_npsso(raw: str) -> str:
    """Accept the bare token or the whole {"npsso": "..."} blob; raise ValueError if it is neither."""
    text = (raw or "").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            match = re.search(r'"npsso"\s*:\s*"([^"]*)"', text)
            text = match.group(1) if match else ""
        else:
            text = data.get("npsso", "") if isinstance(data, dict) else ""
    text = re.sub(r"\s+", "", str(text)).strip("\"'")
    if not _NPSSO.fullmatch(text):
        raise ValueError("That doesn't look like an NPSSO token")
    return text


def parse_duration_minutes(value: Any) -> int:
    """ISO-8601 duration such as PT12H3M4S (or P1DT2H) in whole minutes; 0 when missing or malformed."""
    match = re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", str(value or "").strip(), re.IGNORECASE
    )
    if not match:
        return 0
    days, hours, minutes, seconds = (float(part) if part else 0 for part in match.groups())
    return int(days * 1440 + hours * 60 + minutes + seconds // 60)


_SYMBOLS = re.compile(r"[™®©]")
_PLATFORM_TAG = re.compile(r"\s*(?:[-–—:]\s*)?\(?\s*PS[45](?:\s*(?:&|and|/|,|\+)\s*PS[45])*\s*\)?\s*$", re.IGNORECASE)


def clean_title(title: str) -> str:
    """Drop trademark symbols and trailing platform tags so the title can be compared with IGDB's."""
    text = " ".join(_SYMBOLS.sub("", title or "").split())
    while True:
        stripped = _PLATFORM_TAG.sub("", text).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    return text or " ".join(_SYMBOLS.sub("", title or "").split())


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------------------------------
# authentication


def _token_url() -> str:
    return f"{get_settings().psn_auth_url}/api/authz/v3/oauth/token"


def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=45, **kwargs)
    except httpx.HTTPError as exc:
        raise PSNError("Could not reach PlayStation Network") from exc


def _token_payload(body: dict[str, Any], online_id: str | None) -> dict[str, Any]:
    now = utcnow()
    try:
        return {
            "access_token": str(body["access_token"]),
            "access_expires_at": (now + timedelta(seconds=int(body["expires_in"]))).isoformat(),
            "refresh_token": str(body["refresh_token"]),
            "refresh_expires_at": (now + timedelta(seconds=int(body["refresh_token_expires_in"]))).isoformat(),
            "online_id": online_id,
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise PSNError("PlayStation returned an unexpected sign-in response") from exc


def _token_request(data: dict[str, str]) -> dict[str, Any]:
    response = _request("POST", _token_url(), data=data, headers={"Authorization": BASIC_AUTH})
    if response.status_code in (400, 401):
        raise PSNError(EXPIRED)
    if response.status_code != 200:
        raise PSNError(f"PlayStation sign-in returned HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise PSNError("PlayStation returned invalid JSON") from exc
    if not isinstance(body, dict):
        raise PSNError("PlayStation returned an unexpected sign-in response")
    return body


def _exchange_npsso(npsso: str) -> dict[str, Any]:
    rejected = PSNError("PlayStation rejected the NPSSO token. Sign in at playstation.com and copy a fresh one.")
    response = _request(
        "GET",
        f"{get_settings().psn_auth_url}/api/authz/v3/oauth/authorize",
        params={
            "access_type": "offline",
            "client_id": CLIENT_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE,
        },
        headers={"Cookie": f"npsso={npsso}"},
        follow_redirects=False,
    )
    location = response.headers.get("location", "")
    code = (parse_qs(urlparse(location).query).get("code") or [""])[0]
    if not code:
        raise rejected
    try:
        return _token_request(
            {"code": code, "redirect_uri": REDIRECT_URI, "grant_type": "authorization_code", "token_format": "jwt"}
        )
    except PSNError as exc:
        # The code was just minted, so a 400 here is not "your sign-in expired".
        if str(exc) == EXPIRED:
            raise rejected from exc
        raise


def _fetch_online_id(access_token: str) -> str | None:
    """Best effort: the library sync does not need it, so any failure just means no name is shown."""
    try:
        response = _request(
            "GET",
            f"{get_settings().psn_profile_url}/userProfile/v1/users/me/profile2",
            params={"fields": "onlineId"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if response.status_code != 200:
            return None
        online_id = (response.json().get("profile") or {}).get("onlineId")
    except (PSNError, ValueError, AttributeError):
        return None
    return str(online_id) if online_id else None


def connect(db: Session, profile_id: int, npsso: str) -> dict[str, Any]:
    """Exchange an NPSSO for tokens and store them. The NPSSO itself is never kept."""
    body = _exchange_npsso(npsso)
    payload = _token_payload(body, None)
    payload["online_id"] = _fetch_online_id(payload["access_token"])
    save_credentials(db, profile_id, "psn", payload)
    return {"configured": True, "online_id": payload["online_id"]}


def _access_token(db: Session, profile_id: int) -> str:
    """A valid access token, refreshing (and persisting the new tokens) shortly before it expires."""
    creds = credentials_for(db, profile_id, "psn")
    if not psn_status(creds)["configured"]:
        raise PSNError("Connect PlayStation first")
    expires = _parse_time(creds.get("access_expires_at"))
    if creds.get("access_token") and expires and expires - REFRESH_MARGIN > utcnow():
        return creds["access_token"]
    body = _token_request(
        {
            "refresh_token": creds["refresh_token"],
            "grant_type": "refresh_token",
            "scope": SCOPE,
            "token_format": "jwt",
        }
    )
    payload = _token_payload(body, creds.get("online_id"))
    save_credentials(db, profile_id, "psn", payload)
    return payload["access_token"]


def test_connection(db: Session, profile_id: int) -> dict[str, Any]:
    token = _access_token(db, profile_id)
    creds = credentials_for(db, profile_id, "psn")
    online_id = _fetch_online_id(token) or creds.get("online_id")
    if online_id != creds.get("online_id"):
        save_credentials(db, profile_id, "psn", {**creds, "online_id": online_id})
    return {"connected": True, "online_id": online_id}


# ---------------------------------------------------------------------------------------------------
# library


def _fetch_titles(token: str) -> tuple[list[dict[str, Any]], int]:
    settings = get_settings()
    titles: list[dict[str, Any]] = []
    total: int | None = None
    offset: int | None = 0
    seen: set[int] = set()
    for _ in range(MAX_PAGES):
        if offset is None or offset in seen:
            break
        seen.add(offset)
        response = _request(
            "GET",
            f"{settings.psn_api_url}/api/gamelist/v2/users/me/titles",
            params={"categories": CATEGORIES, "limit": PAGE_SIZE, "offset": offset},
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code == 401:
            raise PSNError(EXPIRED)
        if response.status_code != 200:
            raise PSNError(f"PlayStation returned HTTP {response.status_code}")
        try:
            body = response.json()
        except ValueError as exc:
            raise PSNError("PlayStation returned invalid JSON") from exc
        page = body.get("titles") if isinstance(body, dict) else None
        if not isinstance(page, list):
            raise PSNError("PlayStation returned no complete game list; existing data was left unchanged")
        titles.extend(item for item in page if isinstance(item, dict))
        try:
            total = int(body.get("totalItemCount", len(titles)))
        except (TypeError, ValueError):
            total = len(titles)
        next_offset = body.get("nextOffset")
        offset = int(next_offset) if isinstance(next_offset, int) else None
    if offset is not None or total is None or total != len(titles):
        raise PSNError("PlayStation returned a partial library; existing data was left unchanged")
    return titles, total


def merge_titles(titles: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Collapse titles into one entry per game concept (so PS4 and PS5 versions are one item)."""
    merged: dict[str, dict[str, Any]] = {}
    for item in titles:
        concept = item.get("concept") if isinstance(item.get("concept"), dict) else {}
        concept_id = concept.get("id")
        raw_id = str(item.get("titleId") or "").strip()
        key = f"concept:{concept_id}" if concept_id else raw_id
        if not key:
            continue
        name = str(concept.get("name") or item.get("name") or item.get("localizedName") or raw_id).strip()
        first, last = _parse_time(item.get("firstPlayedDateTime")), _parse_time(item.get("lastPlayedDateTime"))
        platform = PLATFORM_BY_CATEGORY.get(str(item.get("category") or ""))
        entry = merged.setdefault(
            key,
            {
                "title": name,
                "platforms": set(),
                "playtime": 0,
                "play_count": 0,
                "first": None,
                "last": None,
                "image_url": None,
                "titles": [],
            },
        )
        if platform:
            entry["platforms"].add(platform)
        entry["playtime"] += parse_duration_minutes(item.get("playDuration"))
        try:
            entry["play_count"] += int(item.get("playCount") or 0)
        except (TypeError, ValueError):
            pass
        if first and (entry["first"] is None or first < entry["first"]):
            entry["first"] = first
        if last and (entry["last"] is None or last > entry["last"]):
            entry["last"] = last
        entry["image_url"] = entry["image_url"] or item.get("imageUrl") or item.get("localizedImageUrl")
        entry["titles"].append(
            {k: item.get(k) for k in ("titleId", "name", "category", "service", "playCount", "playDuration")}
        )
    return merged


def _store_rows(db: Session, profile_id: int, merged: dict[str, dict[str, Any]]) -> None:
    now = utcnow()
    for key, entry in merged.items():
        row = db.get(PSNLibraryItem, (profile_id, key))
        if row is None:
            row = PSNLibraryItem(
                profile_id=profile_id, title_id=key, source_title=entry["title"], app_type="game", first_seen_at=now
            )
            db.add(row)
        row.source_title = entry["title"][:500]
        row.platforms = ",".join(sorted(entry["platforms"]))
        row.playtime_forever = entry["playtime"]
        row.play_count = entry["play_count"]
        row.first_played_at = entry["first"]
        row.last_played_at = entry["last"]
        row.image_url = (entry["image_url"] or None) and str(entry["image_url"])[:1000]
        row.raw_data = {"titles": entry["titles"]}
        row.last_seen_at = now
    db.flush()


def _attach_game(db: Session, profile_id: int, row: PSNLibraryItem, game: IGDBGame, match_method: str) -> None:
    row.igdb_id = game.igdb_id
    row.match_method = match_method
    row.app_type = "dlc" if is_dlc(game) else "game"
    # PlayStation-owned games land in Owned. An existing card keeps the user's placement.
    ensure_card(db, profile_id, game, default_column="owned")
    link_dlc_parent(db, game)


def run_sync(db: Session, run_id: int) -> None:
    run = db.get(SyncRun, run_id)
    if not run:
        return
    profile_id = run.profile_id
    run.status = "running"
    run.started_at = utcnow()
    db.commit()
    counts = {
        "psn_items": 0,
        "already_matched": 0,
        "matched_by_title": 0,
        "igdb_lookup_errors": 0,
        "unmatched": 0,
        "removed": 0,
    }
    try:
        token = _access_token(db, profile_id)
        titles, reported_count = _fetch_titles(token)
        merged = merge_titles(titles)
        # Only reconcile deletions once the complete response has been validated.
        _store_rows(db, profile_id, merged)
        counts["psn_items"] = len(merged)
        db.commit()

        existing = {
            row.title_id: row
            for row in db.scalars(select(PSNLibraryItem).where(PSNLibraryItem.profile_id == profile_id)).all()
        }
        counts["already_matched"] = sum(1 for key in merged if existing[key].igdb_id is not None)
        for key in merged:
            row = existing[key]
            if row.igdb_id or row.app_type == "other":
                continue
            try:
                game = match_exact_title(db, profile_id, clean_title(row.source_title))
            except IGDBError:
                counts["igdb_lookup_errors"] += 1
                continue
            if game:
                _attach_game(db, profile_id, row, game, "exact_title")
                counts["matched_by_title"] += 1
            db.commit()

        # Remove only items absent from a complete response. A verified IGDB game/card survives.
        for key, row in existing.items():
            if key not in merged:
                db.delete(row)
                counts["removed"] += 1
        db.commit()
        unmatched = select(PSNLibraryItem.title_id).where(
            PSNLibraryItem.profile_id == profile_id,
            PSNLibraryItem.igdb_id.is_(None),
            PSNLibraryItem.app_type.in_(["game", "dlc"]),
        )
        counts["unmatched"] = len(db.scalars(unmatched).all())
        counts["other_items"] = len(
            db.scalars(
                select(PSNLibraryItem.title_id).where(
                    PSNLibraryItem.profile_id == profile_id, PSNLibraryItem.app_type == "other"
                )
            ).all()
        )
        run.status = "completed"
        run.summary = {**counts, "psn_reported_count": reported_count}
        run.finished_at = utcnow()
        db.commit()
    except Exception as exc:
        logger.exception("PSN sync run %s failed", run_id)
        db.rollback()
        run = db.get(SyncRun, run_id)
        if run:
            run.status = "failed"
            run.error_message = (
                str(exc) if isinstance(exc, (IGDBError, PSNError)) else "Sync failed unexpectedly; check server logs."
            )
            run.summary = counts
            run.finished_at = utcnow()
            db.commit()
