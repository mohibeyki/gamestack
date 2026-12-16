"""PlayStation Network library sync (unofficial API; the same flow the psn-api / PSNAWP libraries use).

The user supplies an NPSSO token once. It is exchanged for an access/refresh token pair and then thrown
away: only the tokens are stored (encrypted). Refresh tokens last about two months, after which the
user has to reconnect.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import httpx
from sqlalchemy import and_, cast, delete, func, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import activity
from .achievements import replace_achievements, replace_trophy_groups
from .config import get_settings
from .igdb import (
    EXTERNAL_PLAYSTATION_STORE_US,
    PLATFORM_IDS,
    IGDBError,
    games_for_store_ids,
)
from .integrations import (
    credentials_for,
    delete_credentials,
    link_connection,
    profile_user_id,
    psn_status,
    save_credentials,
)
from .matching import clean_title, link_match, match_titles_phase, normalized_title, unmatched_present
from .models import Achievement, IGDBGame, PsnAccount, PSNLibraryItem, TrophyGroup, utcnow
from .oauth import access_token, refresh_name
from .runs import (
    Phase,
    StepContext,
    SyncSpec,
    among,
    count_rows,
    count_rows_phase,
    keyset_order,
    planned_phase,
    progress_stage,
    remove_absent_phase,
)
from .util import AVATAR_URL_LENGTH, https_url, parse_time, split_list

logger = logging.getLogger(__name__)

CLIENT_ID = "09515159-7237-4370-9b40-3806e67c0891"
REDIRECT_URI = "com.scee.psxandroid.scecompcall://redirect"
SCOPE = "psn:mobile.v2.core psn:clientapp"
BASIC_AUTH = "Basic MDk1MTUxNTktNzIzNy00MzcwLTliNDAtMzgwNmU2N2MwODkxOnVjUGprYTV0bnRCMktxc1A="
CATEGORIES = "ps4_game,ps5_native_game"
PAGE_SIZE = 200
MAX_PAGES = 100
PLATFORM_BY_CATEGORY = {"ps4_game": "PS4", "ps5_native_game": "PS5"}
ALREADY_LINKED = "This PlayStation account is already connected to another Gamestack account"
EXPIRED = "Your PlayStation sign-in has expired. Reconnect PlayStation in the Sync tab."


class PSNError(RuntimeError):
    """A message that is safe to show to the user."""


class PSNLinkConflict(PSNError):
    """The PlayStation account belongs to another Gamestack account."""


class PSNAuthError(PSNError):
    """Sony rejected the stored sign-in itself, as opposed to a transient failure."""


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
        raise PSNAuthError(EXPIRED)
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
    except PSNAuthError as exc:
        # The code was just minted, so a 400 here is not "your sign-in expired".
        raise rejected from exc


def _fetch_profile(access_token: str) -> dict[str, str | None] | None:
    """Best effort: {online_id, account_id, avatar_url} of the signed-in account from one profile call, or None."""
    try:
        response = _request(
            "GET",
            f"{get_settings().psn_profile_url}/userProfile/v1/users/me/profile2",
            params={"fields": "onlineId,accountId,avatarUrls"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if response.status_code != 200:
            return None
        profile = response.json().get("profile") or {}
        online_id, account_id = profile.get("onlineId"), profile.get("accountId")
        avatars = [a for a in profile.get("avatarUrls") or [] if isinstance(a, dict)]
    except (PSNError, ValueError, AttributeError):
        return None
    # Prefer the largest picture; https_url drops anything that is not on an allowed image host.
    avatars.sort(key=lambda a: {"xl": 0, "l": 1, "m": 2, "s": 3}.get(a.get("size"), 9))
    avatar = next((url for url in (https_url(a.get("avatarUrl"), AVATAR_URL_LENGTH) for a in avatars) if url), None)
    return {
        "online_id": str(online_id) if online_id else None,
        "account_id": str(account_id) if account_id else None,
        "avatar_url": avatar,
    }


def _fetch_online_id(access_token: str) -> str | None:
    profile = _fetch_profile(access_token)
    return profile["online_id"] if profile else None


def connect(db: Session, profile_id: int, npsso: str) -> dict[str, Any]:
    """Exchange an NPSSO for tokens and store them, and record which PSN account it is for the profile's user.
    The NPSSO itself is never kept. Without a user (GAMESTACK_AUTH=none) there is nothing to link."""
    body = _exchange_npsso(npsso)
    payload = _token_payload(body, None)
    profile = _fetch_profile(payload["access_token"])
    payload["online_id"] = profile["online_id"] if profile else None
    user_id = profile_user_id(db, profile_id)
    try:
        if user_id is not None:
            if not profile or not profile["account_id"]:
                raise PSNError("Could not read your PlayStation profile. Try again in a moment.")
            link_account(db, user_id, profile)
        save_credentials(db, profile_id, "psn", payload, commit=False)
        db.commit()
    except IntegrityError as exc:  # another account linked the same PSN account in between
        db.rollback()
        raise PSNLinkConflict(ALREADY_LINKED) from exc
    except Exception:
        db.rollback()
        raise
    return {"configured": True, "online_id": payload["online_id"]}


def link_account(db: Session, user_id: int, profile: dict[str, str | None]) -> None:
    """Point the user's single PSN link at this account (no commit). A PSN account of another user is refused."""
    fields = {"online_id": profile["online_id"] or "", "avatar_url": profile["avatar_url"]}
    link_connection(
        db, PsnAccount, "psn_account_id", user_id, str(profile["account_id"]), fields, PSNLinkConflict(ALREADY_LINKED)
    )


def disconnect(db: Session, profile_id: int) -> None:
    """Forget the stored sign-in and the account link together."""
    user_id = profile_user_id(db, profile_id)
    if user_id is not None:
        db.execute(delete(PsnAccount).where(PsnAccount.user_id == user_id))
    delete_credentials(db, profile_id, "psn", commit=False)
    db.commit()


def _access_token(db: Session, profile_id: int) -> str:
    """A valid access token, refreshing (and persisting the new tokens) shortly before it expires."""
    creds = credentials_for(db, profile_id, "psn")
    if not psn_status(creds)["configured"]:
        raise PSNError("Connect PlayStation first")

    def refresh(stored: dict[str, Any]) -> dict[str, Any]:
        body = _token_request(
            {
                "refresh_token": stored["refresh_token"],
                "grant_type": "refresh_token",
                "scope": SCOPE,
                "token_format": "jwt",
            }
        )
        return _token_payload(body, stored.get("online_id"))

    return access_token(db, profile_id, "psn", creds, refresh, PSNAuthError)


def test_connection(db: Session, profile_id: int) -> dict[str, Any]:
    token = _access_token(db, profile_id)
    return {"connected": True, "online_id": refresh_name(db, profile_id, "psn", "online_id", token, _fetch_online_id)}


# ---------------------------------------------------------------------------------------------------
# library: three PlayStation lists, merged into one item per game
#
#   purchased  web GraphQL getPurchasedGameList: PS4/PS5 games the account owns, PS Plus games flagged
#   played     gamelist v2: PS4/PS5 games that have been launched, with playtime
#   trophies   trophy titles: PS3/Vita/PS4/PS5, with completion; linked to games by title id or name
#
# Played is the backbone. Purchased and trophies are optional: if one fails, the sync still completes,
# the failure is reported in the run summary, and nothing that only that list knew about is removed.

PURCHASED_HASH = "827a423f6a8ddca4107ac01395af2ec0eafd8396fc7fa204aaf9b7ed2eefa168"
PURCHASED_PAGE = 24  # what library.playstation.com asks for; larger pages are rejected with HTTP 400
TROPHY_PAGE = 800
LINK_BATCH = 5  # the trophy API takes at most five title ids per request
MAX_LINK_REQUESTS = 40  # per sync; the rest are linked on later syncs or by name
RETRIES = 3
SOURCES = ("purchased", "played", "trophies")
TROPHIES_STOPPED = "trophies_stopped"
GROUPS_STOPPED = "groups_stopped"
_sleep = time.sleep  # replaced in tests


def _platform(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    return {"PS3": "PS3", "PS4": "PS4", "PS5": "PS5", "PSVITA": "Vita", "VITA": "Vita"}.get(text)


def _get_json(url: str, token: str, params: dict[str, Any], what: str, headers: dict[str, str] | None = None) -> Any:
    """GET with a bearer token, backing off on rate limits and server errors."""
    for attempt in range(RETRIES + 1):
        response = _request("GET", url, params=params, headers={"Authorization": f"Bearer {token}", **(headers or {})})
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == RETRIES:
                raise PSNError(f"PlayStation is busy (HTTP {response.status_code}) while reading the {what}")
            try:
                wait = float(response.headers.get("retry-after", ""))
            except ValueError:
                wait = 2.0**attempt
            _sleep(max(0.5, min(wait, 30.0)))
            continue
        if response.status_code == 401:
            raise PSNAuthError(EXPIRED)
        if response.status_code != 200:
            raise PSNError(f"PlayStation returned HTTP {response.status_code} for the {what}")
        try:
            return response.json()
        except ValueError as exc:
            raise PSNError(f"PlayStation returned invalid JSON for the {what}") from exc
    raise PSNError(f"PlayStation could not be read ({what})")  # pragma: no cover


def fetch_played(token: str) -> list[dict[str, Any]]:
    """Every played PS4/PS5 title. Raises PSNError unless the list is complete."""
    url = f"{get_settings().psn_api_url}/api/gamelist/v2/users/me/titles"
    titles: list[dict[str, Any]] = []
    total: int | None = None
    offset: int | None = 0
    seen: set[int] = set()
    for _ in range(MAX_PAGES):
        if offset is None or offset in seen:
            break
        seen.add(offset)
        body = _get_json(url, token, {"categories": CATEGORIES, "limit": PAGE_SIZE, "offset": offset}, "game list")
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
    return titles


def fetch_purchased(token: str) -> list[dict[str, Any]]:
    """Owned PS4/PS5 games, including claimed PS Plus games (unofficial web GraphQL query)."""
    url = f"{get_settings().psn_graphql_url}/api/graphql/v1/op"
    extensions = json.dumps({"persistedQuery": {"version": 1, "sha256Hash": PURCHASED_HASH}})
    games: list[dict[str, Any]] = []
    for page_number in range(MAX_PAGES):
        variables = {
            "isActive": True,
            "platform": ["ps4", "ps5"],
            "size": PURCHASED_PAGE,
            "start": page_number * PURCHASED_PAGE,
            "sortBy": "ACTIVE_DATE",
            "sortDirection": "asc",
        }
        body = _get_json(
            url,
            token,
            {"operationName": "getPurchasedGameList", "variables": json.dumps(variables), "extensions": extensions},
            "purchased games",
            headers={"Content-Type": "application/json"},
        )
        retrieved = ((body or {}).get("data") or {}).get("purchasedTitlesRetrieve") if isinstance(body, dict) else None
        page = retrieved.get("games") if isinstance(retrieved, dict) else None
        if not isinstance(page, list):
            raise PSNError("PlayStation's purchased-games list is unavailable (Sony may have changed it)")
        games.extend(item for item in page if isinstance(item, dict))
        if len(page) < PURCHASED_PAGE:
            return games
    raise PSNError("PlayStation's purchased-games list did not end; it was skipped")


def fetch_trophy_titles(token: str) -> list[dict[str, Any]]:
    """Every trophy list on the account (PS3, Vita, PS4, PS5). Raises PSNError unless complete."""
    url = f"{get_settings().psn_api_url}/api/trophy/v1/users/me/trophyTitles"
    titles: list[dict[str, Any]] = []
    total: int | None = None
    offset = 0
    for _ in range(MAX_PAGES):
        body = _get_json(url, token, {"limit": TROPHY_PAGE, "offset": offset}, "trophy list")
        page = body.get("trophyTitles") if isinstance(body, dict) else None
        if not isinstance(page, list):
            raise PSNError("PlayStation returned no trophy list")
        titles.extend(item for item in page if isinstance(item, dict))
        try:
            total = int(body.get("totalItemCount", len(titles)))
        except (TypeError, ValueError):
            total = len(titles)
        next_offset = body.get("nextOffset")
        if not isinstance(next_offset, int) or next_offset <= offset or not page:
            break
        offset = next_offset
    if total is None or len(titles) < total:
        raise PSNError("PlayStation returned a partial trophy list")
    return titles


def fetch_trophy_links(token: str, title_ids: list[str]) -> dict[str, list[str]]:
    """Map game title ids (CUSA…/PPSA…) to their trophy list ids (NPWR…). Unknown ids map to []."""
    url = f"{get_settings().psn_api_url}/api/trophy/v1/users/me/titles/trophyTitles"
    links: dict[str, list[str]] = {}
    for start in range(0, min(len(title_ids), LINK_BATCH * MAX_LINK_REQUESTS), LINK_BATCH):
        batch = title_ids[start : start + LINK_BATCH]
        body = _get_json(url, token, {"npTitleIds": ",".join(batch)}, "trophy links")
        for title_id in batch:
            links.setdefault(title_id, [])
        for entry in (body.get("titles") if isinstance(body, dict) else None) or []:
            if not isinstance(entry, dict) or not entry.get("npTitleId"):
                continue
            ids = [
                str(t["npCommunicationId"])
                for t in entry.get("trophyTitles") or []
                if isinstance(t, dict) and t.get("npCommunicationId")
            ]
            links[str(entry["npTitleId"])] = ids
    return links


def _new_entry(title: str) -> dict[str, Any]:
    return {
        "title": title,
        "platforms": set(),
        "playtime": 0,
        "play_count": 0,
        "first": None,
        "last": None,
        "image_url": None,
        "titles": [],
        "title_ids": set(),
        "product_ids": set(),
        "sources": set(),
        "memberships": set(),
        "owned": False,
        "categories": set(),
        "trophies": [],
    }


def _concept_key(concept_id: Any, title_id: Any) -> str:
    concept_id = str(concept_id or "").strip()
    return f"concept:{concept_id}" if concept_id and concept_id != "None" else str(title_id or "").strip()


def merge_titles(
    titles: list[dict[str, Any]], purchased: list[dict[str, Any]] | None = None
) -> dict[str, dict[str, Any]]:
    """Collapse played (and purchased) titles into one entry per game concept (PS4 + PS5 = one item)."""
    merged: dict[str, dict[str, Any]] = {}
    by_title: dict[str, str] = {}  # title id -> key of the entry holding it
    for item in purchased or []:
        title_id = str(item.get("titleId") or "").strip()
        # The purchased list usually has no concept id, so it is keyed by title id until a played title
        # (which has one) or a same-named purchase claims it below.
        key = by_title.get(title_id) or _concept_key(item.get("conceptId"), title_id)
        if not key:
            continue
        entry = merged.setdefault(key, _new_entry(str(item.get("name") or title_id).strip()))
        entry["sources"].add("purchased")
        entry["owned"] = True
        entry["memberships"].add(str(item.get("membership") or "NONE").upper())
        if platform := _platform(item.get("platform")):
            entry["platforms"].add(platform)
        if title_id:
            entry["title_ids"].add(title_id)
            by_title[title_id] = key
        if item.get("productId"):
            entry["product_ids"].add(str(item["productId"]))
        image = item.get("image") if isinstance(item.get("image"), dict) else {}
        entry["image_url"] = entry["image_url"] or image.get("url")
    for item in titles:
        concept = item.get("concept") if isinstance(item.get("concept"), dict) else {}
        raw_id = str(item.get("titleId") or "").strip()
        key = _concept_key(concept.get("id"), raw_id)
        if not key:
            continue
        name = str(concept.get("name") or item.get("name") or item.get("localizedName") or raw_id).strip()
        ids = {raw_id} | {str(t).strip() for t in concept.get("titleIds") or [] if str(t).strip()}
        ids.discard("")
        for other in {by_title[t] for t in ids if t in by_title and by_title[t] != key}:
            if other in merged:  # a purchase of this game, keyed by title id: fold it into the concept
                _absorb(merged.setdefault(key, _new_entry(name)), merged.pop(other))
        entry = merged.setdefault(key, _new_entry(name))
        for t in entry["title_ids"] | ids:
            by_title[t] = key
        entry["sources"].add("played")
        if item.get("category"):
            entry["categories"].add(str(item["category"]))
        # The played list says how the game was obtained, so ownership and PS Plus are known even
        # when the purchased list is unavailable. "other" covers trials, demos and free-to-play titles.
        service = str(item.get("service") or "").lower()
        if service.startswith("none"):
            entry["owned"] = True
            entry["memberships"].add("NONE")
        elif service.startswith("ps_plus"):
            entry["memberships"].add("PS_PLUS")
        first, last = parse_time(item.get("firstPlayedDateTime")), parse_time(item.get("lastPlayedDateTime"))
        if platform := PLATFORM_BY_CATEGORY.get(str(item.get("category") or "")):
            entry["platforms"].add(platform)
        if raw_id:
            entry["title_ids"].add(raw_id)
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
    _fold_by_name(merged)
    return merged


def _absorb(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Merge one entry into another (the same game seen under two keys)."""
    for field in ("platforms", "title_ids", "product_ids", "sources", "memberships", "categories"):
        target[field] |= source[field]
    target["titles"] += source["titles"]
    target["trophies"] += source["trophies"]
    target["playtime"] += source["playtime"]
    target["play_count"] += source["play_count"]
    target["owned"] = target["owned"] or source["owned"]
    target["image_url"] = target["image_url"] or source["image_url"]
    if source["first"] and (target["first"] is None or source["first"] < target["first"]):
        target["first"] = source["first"]
    if source["last"] and (target["last"] is None or source["last"] > target["last"]):
        target["last"] = source["last"]


def _fold_by_name(merged: dict[str, dict[str, Any]]) -> None:
    """Purchases still keyed by title id (no concept, never played) join a same-named entry.

    That covers the PS4 and PS5 versions of one purchase, and a PS4 purchase played as its PS5 version.
    A name shared by several concept entries is ambiguous, so those purchases are left alone.
    """
    concepts: dict[str, list[str]] = {}
    for key, entry in merged.items():
        if key.startswith("concept:"):
            concepts.setdefault(normalized_title(clean_title(entry["title"])), []).append(key)
    loose: dict[str, str] = {}
    for key in [k for k in merged if not k.startswith(("concept:", "trophy:"))]:
        name = normalized_title(clean_title(merged[key]["title"]))
        if not name:
            continue
        targets = concepts.get(name, [])
        target = targets[0] if len(targets) == 1 else loose.setdefault(name, key) if not targets else None
        if target and target != key:
            _absorb(merged[target], merged.pop(key))


_NON_GAME_WORDS = re.compile(
    r"\b(demo|beta|trial version|free trial|trial|test server|stage server|public test|playtest|benchmark|"
    r"dynamic theme|theme|avatars?|soundtrack|season pass)\b",
    re.IGNORECASE,
)
_APPS = {
    "spotify",
    "netflix",
    "youtube",
    "youtube tv",
    "twitch",
    "plex",
    "hulu",
    "disney+",
    "disney plus",
    "prime video",
    "amazon prime video",
    "amazon video",
    "crunchyroll",
    "funimation",
    "apple tv",
    "apple tv+",
    "max",
    "hbo max",
    "hbo now",
    "peacock",
    "paramount+",
    "dazn",
    "media player",
    "sharefactory",
    "playstation vue",
    "playstation video",
    "playstation music",
    "vudu",
    "tubi",
    "pluto tv",
    "bbc iplayer",
    "now",
    "now tv",
    "sky go",
    "britbox",
    "mubi",
    "discovery+",
    "espn",
    "nba app",
    "nfl sunday ticket",
    "ufc",
    "wwe network",
    "iheartradio",
    "pandora",
    "tidal",
    "deezer",
    "vimeo",
    "dailymotion",
    "rakuten tv",
    "itvx",
    "all 4",
    "channel 4",
    "my5",
    "stan",
    "crave",
    "starz",
    "showtime",
    "mlb.tv",
    "f1 tv",
}


def looks_like_non_game(entry: dict[str, Any]) -> bool:
    """Apps, demos, betas and themes: stored, but not matched or listed as unmatched games."""
    if any("app" in c or "nongame" in c or "media" in c for c in entry.get("categories") or ()):
        return True
    name = clean_title(entry["title"])
    return name.lower() in _APPS or bool(_NON_GAME_WORDS.search(name))


UNPLAYED_PS_PLUS = and_(
    func.coalesce(PSNLibraryItem.ps_plus, False).is_(True),
    func.coalesce(PSNLibraryItem.playtime_forever, 0) <= 0,
    func.coalesce(PSNLibraryItem.trophy_progress, 0) <= 0,
)  # a claimed PS Plus game with no playtime and no earned trophies: kept, but out of the library


def listed_unmatched() -> Any:
    """SQL filter for rows shown as unmatched games (everything but UNPLAYED_PS_PLUS)."""
    return and_(
        PSNLibraryItem.igdb_id.is_(None),
        PSNLibraryItem.app_type.in_(["game", "dlc"]),
        or_(
            func.coalesce(PSNLibraryItem.ps_plus, False).is_(False),
            func.coalesce(PSNLibraryItem.playtime_forever, 0) > 0,
            func.coalesce(PSNLibraryItem.trophy_progress, 0) > 0,
        ),
    )


# Trophies of one list: its definitions, and the account's earned state. At most this many lists per sync
# (two requests each); the rest follow on later syncs, most recently played first.
ACHIEVEMENT_LIST_LIMIT = 150
TROPHY_TYPES = {"bronze", "silver", "gold", "platinum"}


def trophy_service(platform: Any) -> str:
    """npServiceName: PS5 lists use trophy2, PS3/PS4/Vita use trophy."""
    return "trophy2" if "PS5" in str(platform or "").upper() else "trophy"


def trophy_marker(title: dict[str, Any]) -> str:
    """Changes whenever Sony reports different progress for a trophy list, so unchanged lists are not fetched."""
    earned = title.get("earnedTrophies") if isinstance(title.get("earnedTrophies"), dict) else {}
    counts = ",".join(f"{kind}={earned.get(kind) or 0}" for kind in ("platinum", "gold", "silver", "bronze"))
    return f"{title.get('progress') or 0}|{counts}|{title.get('lastUpdatedDateTime') or ''}"


def _rate(value: Any) -> float | None:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def fetch_trophy_list(token: str, np_id: str, service: str) -> list[dict[str, Any]]:
    """Every trophy of one list with the account's earned state, as achievement dicts. Raises PSNError."""
    base = f"{get_settings().psn_api_url}/api/trophy/v1"
    path = f"npCommunicationIds/{quote(np_id, safe='')}/trophyGroups/all/trophies"
    params = {"npServiceName": service}
    defined = _get_json(f"{base}/{path}", token, params, "trophy details")
    mine = _get_json(f"{base}/users/me/{path}", token, params, "earned trophies")
    listed = defined.get("trophies") if isinstance(defined, dict) else None
    if not isinstance(listed, list):
        raise PSNError("PlayStation returned no trophy details")
    earned = {
        t.get("trophyId"): t
        for t in (mine.get("trophies") if isinstance(mine, dict) else None) or []
        if isinstance(t, dict)
    }
    out = []
    for trophy in listed:
        if not isinstance(trophy, dict) or trophy.get("trophyId") is None:
            continue
        state = earned.get(trophy["trophyId"], {})
        kind = str(trophy.get("trophyType") or "").lower()
        out.append(
            {
                "achievement_id": str(trophy["trophyId"]),
                "name": trophy.get("trophyName"),
                "description": trophy.get("trophyDetail"),
                "icon_url": trophy.get("trophyIconUrl"),
                "hidden": bool(trophy.get("trophyHidden")),
                "earned": bool(state.get("earned")),
                "earned_at": parse_time(state.get("earnedDateTime")),
                "rarity": _rate(trophy.get("trophyEarnedRate", state.get("trophyEarnedRate"))),
                "trophy_type": kind if kind in TROPHY_TYPES else None,
                "group_id": str(trophy.get("trophyGroupId") or "default")[:20],
            }
        )
    return out


def fetch_trophy_groups(token: str, np_id: str, service: str) -> list[dict[str, Any]]:
    """The trophy groups of one list (the base game "default" and each DLC pack) with their names. Raises PSNError."""
    url = f"{get_settings().psn_api_url}/api/trophy/v1/npCommunicationIds/{quote(np_id, safe='')}/trophyGroups"
    body = _get_json(url, token, {"npServiceName": service}, "trophy groups")
    listed = body.get("trophyGroups") if isinstance(body, dict) else None
    if not isinstance(listed, list):
        raise PSNError("PlayStation returned no trophy groups")
    return [
        {
            "group_id": str(group.get("trophyGroupId") or "default")[:20],
            "name": str(group.get("trophyGroupName") or "").strip() or None,
            "icon_url": group.get("trophyGroupIconUrl"),
        }
        for group in listed
        if isinstance(group, dict)
    ]


# A trophy list that failed is left alone for this long.
TROPHY_RETRY = timedelta(days=1)


def _backed_off(failure: Any) -> bool:
    """Whether a list's failure marker ({"retry_at"} in raw_data) still says to leave it alone."""
    try:
        return datetime.fromisoformat(str(failure["retry_at"])) > utcnow()
    except (KeyError, TypeError, ValueError):
        return False


def _trophy_plan(db: Session, profile_id: int, merged: dict[str, dict[str, Any]]) -> list[list[Any]]:
    """The trophy lists whose progress changed since they were last read, most recently played first, as
    [number, item key, list id, service, marker, list ids the item has now]."""
    todo: list[tuple[str, str, dict[str, Any], str]] = []
    for key, entry in merged.items():
        row = db.get(PSNLibraryItem, (profile_id, key))
        known = (row.raw_data or {}).get("trophy_markers") or {} if row else {}
        failed = (row.raw_data or {}).get("trophy_failures") or {} if row else {}
        for title in entry["trophies"]:
            np_id = str(title.get("npCommunicationId") or "").strip()
            if np_id and known.get(np_id) != trophy_marker(title) and not _backed_off(failed.get(np_id)):
                todo.append((key, np_id, title, trophy_marker(title)))
    todo.sort(key=lambda t: str(t[2].get("lastUpdatedDateTime") or ""), reverse=True)
    return [
        [
            number,
            key,
            np_id,
            trophy_service(title.get("trophyTitlePlatform")),
            marker,
            sorted({str(t.get("npCommunicationId") or "").strip() for t in merged[key]["trophies"]}),
        ]
        for number, (key, np_id, title, marker) in enumerate(todo[:ACHIEVEMENT_LIST_LIMIT])
    ]


def _group_candidates(merged: dict[str, dict[str, Any]]) -> list[list[str]]:
    return [
        [key, np_id, trophy_service(title.get("trophyTitlePlatform"))]
        for key, entry in merged.items()
        for title in entry["trophies"]
        if (np_id := str(title.get("npCommunicationId") or "").strip())
    ]


def _stop_reading(ctx: StepContext, flag: str, source: str, reason: str) -> None:
    ctx.data[flag] = True
    ctx.skipped.append({"source": source, "error": reason})


TROPHY_FIELDS = ("trophy_markers", "trophy_failures")


def _other_holders(profile_id: int, key: str, np_id: str):
    """The items other than `key` that still hold the trophy list, as a marker or as a failure."""
    raw = cast(PSNLibraryItem.raw_data, JSONB)
    return select(PSNLibraryItem).where(
        PSNLibraryItem.profile_id == profile_id,
        PSNLibraryItem.title_id != key,
        or_(*(raw[field].has_key(np_id) for field in TROPHY_FIELDS)),
    )


def _read_trophy_list(ctx: StepContext, item: list[Any]) -> None:
    """Fetch the trophies of one list. Never raises: a list that fails is remembered on its item (`trophy_failures` in
    raw_data) and tried again after a day, so lists that keep failing cannot block the others; three failures in a
    row (or an expired sign-in) end the pass."""
    _, key, np_id, service, marker, current = item
    if ctx.data.get(TROPHIES_STOPPED):
        return
    db, profile_id = ctx.db, ctx.profile_id
    try:
        items = fetch_trophy_list(_access_token(db, profile_id), np_id, service)
    except PSNError as exc:
        ctx.counts["achievements_failed"] += 1
        logger.warning("PSN trophies for %s skipped: %s", np_id, exc)
        ctx.data["trophy_failure_streak"] = ctx.data.get("trophy_failure_streak", 0) + 1
        if not isinstance(exc, PSNAuthError):
            row = db.get(PSNLibraryItem, (profile_id, key))
            raw = dict(row.raw_data or {})
            marks = dict(raw.get("trophy_failures") or {})
            marks[np_id] = {"retry_at": (utcnow() + TROPHY_RETRY).isoformat()}
            row.raw_data = {**raw, "trophy_failures": marks}
        db.commit()
        if isinstance(exc, PSNAuthError) or ctx.data["trophy_failure_streak"] >= 3:
            _stop_reading(ctx, TROPHIES_STOPPED, "trophy details", str(exc))
        return
    ctx.data["trophy_failure_streak"] = 0
    replace_achievements(db, profile_id, "psn", key, np_id, items)
    try:  # names are a nicety: without them groups show as "DLC 1", "DLC 2"; what was stored stays
        groups = fetch_trophy_groups(_access_token(db, profile_id), np_id, service)
    except PSNError as exc:
        logger.warning("PSN trophy group names for %s skipped: %s", np_id, exc)
    else:
        replace_trophy_groups(db, np_id, groups)
    # A list can move between items (a new title link, a renamed game): the rows follow it, and the item
    # it left no longer claims it. Rows of lists this item no longer has are dropped.
    db.execute(
        delete(Achievement).where(
            Achievement.profile_id == profile_id,
            Achievement.store == "psn",
            Achievement.item_key == key,
            Achievement.game_key.not_in(current),
        )
    )
    for other in db.scalars(_other_holders(profile_id, key, np_id)):
        raw = dict(other.raw_data or {})
        for field in TROPHY_FIELDS:
            raw[field] = {k: v for k, v in (raw.get(field) or {}).items() if k != np_id}
        other.raw_data = raw
    row = db.get(PSNLibraryItem, (profile_id, key))
    raw = dict(row.raw_data or {})
    marks = {k: v for k, v in (raw.get("trophy_failures") or {}).items() if k != np_id}
    row.raw_data = {
        **raw,
        "trophy_markers": {**(raw.get("trophy_markers") or {}), np_id: marker},
        "trophy_failures": marks,
    }
    ctx.counts["achievements_checked"] += 1
    db.commit()


# Trophy lists whose group names are looked up per sync, apart from the lists read in full.
GROUP_BACKFILL_LIMIT = 100


def _group_plan(ctx: StepContext) -> list[list[Any]]:
    """The lists that have stored trophies but no `trophy_groups` rows, as [number, item key, list id, service].

    Lists read before group names were stored are unchanged, so the pass above skips them. A list whose groups came
    back empty is marked `done` and one that failed is marked with a `retry_at` a day away (both in the item's
    `trophy_group_checks` raw_data), so neither is asked again on every sync."""
    candidates = ctx.data.pop("group_candidates", [])
    if ctx.data.get(TROPHIES_STOPPED):
        return []
    have = set(ctx.db.scalars(select(TrophyGroup.np_communication_id).distinct()))
    todo: list[list[Any]] = []
    queued: set[str] = set()
    for key, np_id, service in candidates:
        row = ctx.db.get(PSNLibraryItem, (ctx.profile_id, key))
        raw = (row.raw_data or {}) if row else {}
        check = (raw.get("trophy_group_checks") or {}).get(np_id)
        if np_id in have or np_id in queued or np_id not in (raw.get("trophy_markers") or {}):
            continue
        if check and (check.get("done") or _backed_off(check)):
            continue
        queued.add(np_id)
        todo.append([len(todo), key, np_id, service])
    return todo[:GROUP_BACKFILL_LIMIT]


def _read_trophy_groups(ctx: StepContext, item: list[Any]) -> None:
    """Fetch the group names of one list; only the groups endpoint is called, never the trophies. Best effort like
    the fetch it repeats: an expired sign-in or three failures in a row end the pass."""
    _, key, np_id, service = item
    if ctx.data.get(GROUPS_STOPPED):
        return
    check: dict[str, Any] | None = None
    try:
        groups = fetch_trophy_groups(_access_token(ctx.db, ctx.profile_id), np_id, service)
    except PSNError as exc:
        logger.warning("PSN trophy group names for %s skipped: %s", np_id, exc)
        if isinstance(exc, PSNAuthError):
            _stop_reading(ctx, GROUPS_STOPPED, "trophy groups", str(exc))
            return
        ctx.data["group_failure_streak"] = ctx.data.get("group_failure_streak", 0) + 1
        check = {"retry_at": (utcnow() + TROPHY_RETRY).isoformat()}
    else:
        ctx.data["group_failure_streak"] = 0
        replace_trophy_groups(ctx.db, np_id, groups)
        if not groups:
            check = {"done": True}
    if check:
        row = ctx.db.get(PSNLibraryItem, (ctx.profile_id, key))
        raw = dict(row.raw_data or {})
        row.raw_data = {**raw, "trophy_group_checks": {**(raw.get("trophy_group_checks") or {}), np_id: check}}
    ctx.db.commit()
    if ctx.data["group_failure_streak"] >= 3:
        _stop_reading(ctx, GROUPS_STOPPED, "trophy groups", "PlayStation would not give the trophy group names")


def attach_trophies(
    merged: dict[str, dict[str, Any]], trophy_titles: list[dict[str, Any]], links: dict[str, list[str]]
) -> int:
    """Attach trophy lists to games: by title-id link, else by unique matching name, else as their own item.

    Returns how many trophy lists were attached to an existing game.
    """
    by_trophy_id: dict[str, str] = {}
    for key, entry in merged.items():
        for title_id in entry["title_ids"]:
            for np_id in links.get(title_id, []):
                by_trophy_id.setdefault(np_id, key)
    by_name: dict[str, list[str]] = {}
    for key, entry in merged.items():
        by_name.setdefault(normalized_title(clean_title(entry["title"])), []).append(key)
    attached = 0
    for trophy in trophy_titles:
        np_id = str(trophy.get("npCommunicationId") or "").strip()
        if not np_id:
            continue
        name = str(trophy.get("trophyTitleName") or np_id).strip()
        key = by_trophy_id.get(np_id)
        if key is None:
            same_name = by_name.get(normalized_title(clean_title(name)), [])
            key = same_name[0] if len(same_name) == 1 else None
        if key is None:
            key = f"trophy:{np_id}"
            merged.setdefault(key, _new_entry(name))
            merged[key]["image_url"] = merged[key]["image_url"] or trophy.get("trophyTitleIconUrl")
        else:
            attached += 1
        entry = merged[key]
        entry["sources"].add("trophies")
        for part in split_list(trophy.get("trophyTitlePlatform")):
            if platform := _platform(part):
                entry["platforms"].add(platform)
        entry["trophies"].append(trophy)
    return attached


def _trophy_summary(trophies: list[dict[str, Any]]) -> dict[str, Any]:
    progress = 0
    platinum = False
    last = None
    for trophy in trophies:
        try:
            progress = max(progress, int(trophy.get("progress") or 0))
        except (TypeError, ValueError):
            pass
        earned = trophy.get("earnedTrophies") if isinstance(trophy.get("earnedTrophies"), dict) else {}
        try:
            platinum = platinum or int(earned.get("platinum") or 0) > 0
        except (TypeError, ValueError):
            pass
        when = parse_time(trophy.get("lastUpdatedDateTime"))
        if when and (last is None or when > last):
            last = when
    return {"progress": min(progress, 100), "platinum": platinum, "last": last}


def _sources_of(row: PSNLibraryItem) -> set[str]:
    return set(split_list(row.sources)) or {"played"}


def _store_rows(db: Session, profile_id: int, merged: dict[str, dict[str, Any]], failed: set[str]) -> None:
    """Write merged entries. Fields that come from a list which failed this run keep their old values."""
    now = utcnow()
    stored: list[PSNLibraryItem] = []
    for key, entry in merged.items():
        row = db.get(PSNLibraryItem, (profile_id, key))
        previous: set[str] = set()
        if row is None:
            row = PSNLibraryItem(
                profile_id=profile_id,
                title_id=key,
                source_title=entry["title"][:500],
                app_type="other" if looks_like_non_game(entry) else "game",
                first_seen_at=now,
            )
            db.add(row)
        else:
            previous = _sources_of(row)
        sources = entry["sources"] | (previous & failed)
        raw = dict(row.raw_data or {})
        row.source_title = entry["title"][:500]
        row.sources = ",".join(s for s in SOURCES if s in sources)
        known_platforms = set(split_list(row.platforms)) if previous & failed else set()
        row.platforms = ",".join(sorted(entry["platforms"] | known_platforms))
        if "played" not in failed:
            played = "played" in entry["sources"]  # trophy-only and bought-but-never-played items have no playtime
            row.playtime_forever = entry["playtime"] if played else None
            row.play_count = entry["play_count"] if played else None
            row.first_played_at = entry["first"]
            row.last_played_at = entry["last"]
            raw["titles"] = entry["titles"]
        memberships = entry["memberships"]
        if memberships or not failed & {"purchased", "played"}:
            row.ps_plus = bool(memberships) and memberships <= {"PS_PLUS"}
        if entry["owned"] or not failed & {"purchased", "played"}:
            raw["owned"] = entry["owned"]
        if "purchased" not in failed:
            raw["product_ids"] = sorted(entry["product_ids"])
        if "trophies" not in failed:
            summary = _trophy_summary(entry["trophies"])
            row.trophy_progress = summary["progress"] if entry["trophies"] else None
            row.platinum = summary["platinum"]
            row.last_trophy_at = summary["last"]
        raw["title_ids"] = sorted(entry["title_ids"] | set(raw.get("title_ids") or []))
        row.image_url = https_url(entry["image_url"]) or row.image_url
        row.raw_data = raw
        row.last_seen_at = now
        stored.append(row)
    db.flush()
    if "played" not in failed:
        activity.record_snapshots(
            db, profile_id, "psn", [(row.title_id, row.igdb_id, row.playtime_forever) for row in stored], now
        )


# ---------------------------------------------------------------------------------------------------
# matching


def igdb_platforms(row: PSNLibraryItem) -> list[int]:
    ids = [PLATFORM_IDS[p] for p in split_list(row.platforms) if p in PLATFORM_IDS]
    return ids or [PLATFORM_IDS["PS4"], PLATFORM_IDS["PS5"]]


def _default_column(row: PSNLibraryItem) -> str:
    """A new card goes to Completed when the trophies say so, otherwise Owned. Existing cards stay put."""
    return "completed" if is_perfect(row.platinum, row.trophy_progress) else "owned"


def is_perfect(platinum: bool | None, trophy_progress: int | None) -> bool:
    """Every trophy earned: a platinum, or 100% progress (games without a platinum trophy)."""
    return bool(platinum) or (trophy_progress or 0) >= 100


def _plan_store_id_matches(ctx: StepContext) -> list[list[Any]]:
    """[title id, IGDB id] for each game row of this sync whose Store product ids lead to exactly one game."""
    rows = ctx.db.scalars(
        select(PSNLibraryItem)
        .where(
            PSNLibraryItem.profile_id == ctx.profile_id,
            *unmatched_present(ctx, PSNLibraryItem, "title_id", (~UNPLAYED_PS_PLUS,)),
        )
        .order_by(keyset_order(PSNLibraryItem.title_id))
    ).all()
    product_ids = sorted({pid for row in rows for pid in (row.raw_data or {}).get("product_ids") or []})
    try:
        games = games_for_store_ids(ctx.db, product_ids, EXTERNAL_PLAYSTATION_STORE_US)
    except IGDBError:
        ctx.counts["igdb_lookup_errors"] += 1
        return []
    plan = []
    for row in rows:
        found = {games[pid].igdb_id for pid in (row.raw_data or {}).get("product_ids") or [] if pid in games}
        if len(found) == 1:
            plan.append([row.title_id, next(iter(found))])
    return plan


def _link_store_id_match(ctx: StepContext, planned: list[Any]) -> None:
    title_id, igdb_id = planned
    row = ctx.db.get(PSNLibraryItem, (ctx.profile_id, title_id))
    game = ctx.db.get(IGDBGame, igdb_id)
    if row is not None and game is not None and row.igdb_id is None:
        link_match(ctx, row, game, "store_id", _default_column(row))
        ctx.counts["matched_by_store_id"] += 1


# ---------------------------------------------------------------------------------------------------
# sync


def _fetch_library(ctx: StepContext) -> bool:
    """Read all lists from Sony, merge them, store the rows and plan the rest of the sync. One call, as the lists are
    merged as a whole."""
    started = time.monotonic()
    db, profile_id, counts = ctx.db, ctx.profile_id, ctx.counts
    token = _access_token(db, profile_id)
    failed: set[str] = set()
    errors: list[PSNError] = []

    def optional(source: str, fetch):
        try:
            return fetch()
        except PSNAuthError:
            raise
        except PSNError as exc:
            failed.add(source)
            errors.append(exc)
            ctx.skipped.append({"source": source, "error": str(exc)})
            logger.warning("PSN %s list skipped: %s", source, exc)
            return []

    progress_stage("Reading played games")
    played = optional("played", lambda: fetch_played(token))
    progress_stage("Reading purchased games")
    purchased = optional("purchased", lambda: fetch_purchased(token))
    progress_stage("Reading trophy titles")
    trophies = optional("trophies", lambda: fetch_trophy_titles(token))
    if failed >= set(SOURCES):
        raise errors[0]
    counts.update(
        played_items=len(played),
        purchased_items=len(purchased),
        trophy_titles=len(trophies),
        psn_reported_count=len(played),
    )

    merged = merge_titles(played, purchased)
    if trophies:
        # Title id -> trophy list links are cached on the rows; only ask Sony about new title ids.
        known: dict[str, list[str]] = {}
        for row in db.scalars(select(PSNLibraryItem).where(PSNLibraryItem.profile_id == profile_id)):
            known.update((row.raw_data or {}).get("trophy_links") or {})
        unknown = sorted({tid for entry in merged.values() for tid in entry["title_ids"]} - set(known))
        progress_stage("Finding trophy lists")
        fresh = optional("trophy_links", lambda: fetch_trophy_links(token, unknown)) if unknown else {}
        failed.discard("trophy_links")
        links = {**known, **(fresh or {})}
        counts["linked_trophies"] = attach_trophies(merged, trophies, links)
        for entry in merged.values():
            entry["trophy_links"] = {tid: links[tid] for tid in entry["title_ids"] if tid in links}

    progress_stage("Saving library")
    _store_rows(db, profile_id, merged, failed)
    for key, entry in merged.items():
        if entry.get("trophy_links"):
            row = db.get(PSNLibraryItem, (profile_id, key))
            row.raw_data = {**(row.raw_data or {}), "trophy_links": entry["trophy_links"]}
    counts["psn_items"] = len(merged)
    db.commit()

    ctx.data.update(present=sorted(merged), failed_sources=sorted(failed))
    reading_trophies = "trophies" not in failed
    ctx.data["trophy_plan"] = _trophy_plan(db, profile_id, merged) if reading_trophies else []
    ctx.data["group_candidates"] = _group_candidates(merged) if reading_trophies else []
    in_sync = among(PSNLibraryItem.title_id, ctx.data["present"])
    counts["already_matched"] = count_rows(db, PSNLibraryItem, profile_id, in_sync, PSNLibraryItem.igdb_id.is_not(None))
    counts["ps_plus_unplayed"] = count_rows(
        db, PSNLibraryItem, profile_id, in_sync, PSNLibraryItem.igdb_id.is_(None), UNPLAYED_PS_PLUS
    )
    logger.info("PSN library fetch took %.1f s", time.monotonic() - started)
    return True


SYNC = SyncSpec(
    count_keys=(
        "psn_items",
        "purchased_items",
        "played_items",
        "trophy_titles",
        "linked_trophies",
        "already_matched",
        "matched_by_store_id",
        "matched_by_platform_search",
        "matched_by_title",
        "igdb_lookup_errors",
        "unmatched",
        "ps_plus_unplayed",
        "removed",
        "achievements_checked",
        "achievements_failed",
    ),
    user_errors=(IGDBError, PSNError),
    phases=(
        Phase("fetch", "Reading your library", _fetch_library),
        planned_phase(
            "trophy_lists",
            "Reading trophy lists",
            lambda ctx: ctx.data.pop("trophy_plan"),
            _read_trophy_list,
        ),
        planned_phase("trophy_groups", "Reading trophy groups", _group_plan, _read_trophy_groups),
        planned_phase("match_ids", "Matching games by store id", _plan_store_id_matches, _link_store_id_match),
        match_titles_phase(PSNLibraryItem, "title_id", _default_column, igdb_platforms, (~UNPLAYED_PS_PLUS,)),
        remove_absent_phase(
            PSNLibraryItem, "title_id", "psn", lambda row, failed_sources: bool(_sources_of(row) & failed_sources)
        ),
        count_rows_phase(
            PSNLibraryItem,
            {"unmatched": listed_unmatched(), "other_items": PSNLibraryItem.app_type == "other"},
        ),
    ),
)
