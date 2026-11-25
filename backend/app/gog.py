"""GOG library sync (unofficial API; the GOG Galaxy sign-in that lgogdownloader, Heroic and gogdl use).

GOG has no public API. The user signs in at GOG's own login page and pastes the `code` (or the whole
final redirect URL) back. It is exchanged for an access/refresh token pair and thrown away: only the
tokens are stored (encrypted). GOG documents no refresh-token lifetime, so the sign-in lasts until a
refresh is rejected, after which the user has to reconnect.

Only ownership and titles are synced: playtime would take one Galaxy gameplay request per game.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .board import ensure_card, is_dlc, link_dlc_parent
from .config import get_settings
from .igdb import (
    EXTERNAL_GOG,
    IGDBError,
    add_game_by_id,
    external_game_map,
)
from .integrations import GOG_CLIENT_ID, credentials_for, gog_redirect_uri, gog_status, save_credentials
from .models import GOGLibraryItem, IGDBGame, SyncRun, utcnow
from .psn import title_variants
from .runs import claim_run, heartbeat
from .steam import match_exact_title

logger = logging.getLogger(__name__)

# The GOG Galaxy client's own OAuth client. These are public values, published in every open-source GOG
# client (lgogdownloader, Heroic, gogdl, minigalaxy), not a secret of this project.
CLIENT_ID = GOG_CLIENT_ID
CLIENT_SECRET = "9d85c43b1482497dbbce61f6e4aa173a433796eeae2ca8c5f6129f2dc4de46d9"
MAX_PAGES = 100
REFRESH_MARGIN = timedelta(seconds=60)
EXPIRED = "Your GOG sign-in has expired. Reconnect GOG in the Sync tab."


class GOGError(RuntimeError):
    """A message that is safe to show to the user."""


class GOGAuthError(GOGError):
    """GOG rejected the stored sign-in itself (invalid grant or 401), as opposed to a transient failure."""


# ---------------------------------------------------------------------------------------------------
# input parsing

_CODE = re.compile(r"[A-Za-z0-9_\-]{10,512}")


def parse_code(raw: str) -> str:
    """Accept the bare code or the whole redirect URL (or anything containing `code=...`)."""
    text = (raw or "").strip().strip("\"'")
    found = re.search(r"[?&#]code=([^&#\s]+)", text) or re.match(r"code=([^&#\s]+)", text)
    if found:
        text = found.group(1)
    elif "://" in text:
        text = (parse_qs(urlparse(text).query).get("code") or [""])[0]
    text = re.sub(r"\s+", "", text).strip("\"'")
    if not _CODE.fullmatch(text):
        raise ValueError("That doesn't look like a GOG code or redirect URL")
    return text


# ---------------------------------------------------------------------------------------------------
# authentication


def _request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, url, timeout=45, **kwargs)
    except httpx.HTTPError as exc:
        raise GOGError("Could not reach GOG") from exc


def _parse_time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _error_code(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    return str(body.get("error") or "") if isinstance(body, dict) else ""


def _token_request(params: dict[str, str]) -> dict[str, Any]:
    # The Galaxy client's token endpoint takes its parameters in the query string.
    response = _request(
        "GET",
        f"{get_settings().gog_auth_url}/token",
        params={"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, **params},
    )
    if response.status_code == 401 or (response.status_code == 400 and _error_code(response) == "invalid_grant"):
        raise GOGAuthError(EXPIRED)
    if response.status_code != 200:
        raise GOGError(f"GOG sign-in returned HTTP {response.status_code}")
    try:
        body = response.json()
    except ValueError as exc:
        raise GOGError("GOG returned invalid JSON") from exc
    if not isinstance(body, dict):
        raise GOGError("GOG returned an unexpected sign-in response")
    return body


def _token_payload(body: dict[str, Any], username: str | None) -> dict[str, Any]:
    try:
        return {
            "access_token": str(body["access_token"]),
            "access_expires_at": (utcnow() + timedelta(seconds=int(body["expires_in"]))).isoformat(),
            "refresh_token": str(body["refresh_token"]),
            "user_id": str(body.get("user_id") or ""),
            "username": username,
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise GOGError("GOG returned an unexpected sign-in response") from exc


def _exchange_code(code: str) -> dict[str, Any]:
    try:
        return _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": gog_redirect_uri()})
    except GOGAuthError as exc:
        # The code was just pasted, so a rejection here means the code is wrong, used up or too old.
        raise GOGError(
            "GOG rejected that code. Codes work once and expire quickly: sign in again and paste a fresh one."
        ) from exc


def _fetch_username(access_token: str) -> str | None:
    """Best effort: the library sync does not need it, so any failure just means no name is shown."""
    try:
        response = _request(
            "GET",
            f"{get_settings().gog_embed_url}/userData.json",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if response.status_code != 200:
            return None
        username = response.json().get("username")
    except (GOGError, ValueError, AttributeError):
        return None
    return str(username) if username else None


def connect(db: Session, profile_id: int, code: str) -> dict[str, Any]:
    """Exchange a login code for tokens and store them. The code itself is never kept."""
    payload = _token_payload(_exchange_code(code), None)
    payload["username"] = _fetch_username(payload["access_token"])
    save_credentials(db, profile_id, "gog", payload)
    return {"configured": True, "username": payload["username"]}


def _access_token(db: Session, profile_id: int) -> str:
    """A valid access token, refreshing (and persisting the new tokens) shortly before it expires."""
    creds = credentials_for(db, profile_id, "gog")
    if not gog_status(creds)["configured"]:
        raise GOGError("Connect GOG first")
    expires = _parse_time(creds.get("access_expires_at"))
    if creds.get("access_token") and expires and expires - REFRESH_MARGIN > utcnow():
        return creds["access_token"]
    try:
        body = _token_request({"grant_type": "refresh_token", "refresh_token": creds["refresh_token"]})
    except GOGAuthError:
        # Re-read first: a concurrent sync may have refreshed successfully, and that must not be overwritten.
        latest = credentials_for(db, profile_id, "gog")
        if latest.get("refresh_token") != creds["refresh_token"]:
            if latest.get("access_token"):
                return latest["access_token"]
        else:
            _flag_reconnect(db, profile_id, latest)
        raise
    payload = _token_payload(body, creds.get("username"))
    payload["user_id"] = payload["user_id"] or creds.get("user_id", "")
    save_credentials(db, profile_id, "gog", payload)
    return payload["access_token"]


def _flag_reconnect(db: Session, profile_id: int, creds: dict[str, Any]) -> None:
    """Remember that GOG rejected the sign-in, so the UI asks to reconnect and auto-sync stops trying."""
    save_credentials(db, profile_id, "gog", {**creds, "needs_reconnect": True})


def test_connection(db: Session, profile_id: int) -> dict[str, Any]:
    token = _access_token(db, profile_id)
    creds = credentials_for(db, profile_id, "gog")
    username = _fetch_username(token) or creds.get("username")
    if username != creds.get("username"):
        save_credentials(db, profile_id, "gog", {**creds, "username": username})
    return {"connected": True, "username": username}


# ---------------------------------------------------------------------------------------------------
# library
#
# account/getFilteredProducts?mediaType=1 lists the games the account owns with their titles and an
# `isGame` flag, one page per request, so it needs the fewest calls (user/data/games has ids only, and
# api.gog.com/products needs a second round of batch calls for titles and types).


def fetch_owned(token: str) -> tuple[list[dict[str, Any]], int | None]:
    """Every owned product (all pages) and the total GOG reported. Raises GOGError unless the list is complete."""
    url = f"{get_settings().gog_embed_url}/account/getFilteredProducts"
    products: dict[str, dict[str, Any]] = {}
    total_pages: int = 1
    reported: int | None = None
    page = 1
    while page <= min(total_pages, MAX_PAGES):
        response = _request(
            "GET", url, params={"mediaType": 1, "page": page}, headers={"Authorization": f"Bearer {token}"}
        )
        if response.status_code in (401, 403):
            raise GOGAuthError(EXPIRED)
        if response.status_code != 200:
            raise GOGError(f"GOG returned HTTP {response.status_code} for the owned games list")
        try:
            body = response.json()
            items = body["products"]
            total_pages = int(body.get("totalPages") or 1)
            total = body.get("totalProducts")
            reported = int(total) if total is not None else None
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise GOGError("GOG returned an unexpected owned games list") from exc
        if not isinstance(items, list):
            raise GOGError("GOG returned an unexpected owned games list")
        for item in items:
            if isinstance(item, dict) and item.get("id") is not None:
                products[str(item["id"])] = item
        page += 1
    if total_pages > MAX_PAGES:
        raise GOGError("GOG returned more pages than expected; existing data was left unchanged")
    if reported is not None and reported != len(products):
        raise GOGError("GOG returned a partial library; existing data was left unchanged")
    return list(products.values()), reported


def _image_url(item: dict[str, Any]) -> str | None:
    """Product images are listed as protocol-relative base URLs; GOG's image CDN adds the size suffix."""
    image = str(item.get("image") or "")
    if not image:
        return None
    return ("https:" + image if image.startswith("//") else image) + "_product_card_v2_thumbnail_271.jpg"


def _is_game(item: dict[str, Any]) -> bool:
    return item.get("isGame", True) is not False and not item.get("isMovie")


def _store_rows(db: Session, profile_id: int, products: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    now = utcnow()
    current: dict[str, dict[str, Any]] = {}
    for item in products:
        product_id = str(item["id"])
        title = " ".join(str(item.get("title") or f"GOG product {product_id}").split())
        raw = {k: item[k] for k in ("id", "slug", "title", "isGame", "isMovie") if k in item}
        current[product_id] = item
        row = db.get(GOGLibraryItem, (profile_id, product_id))
        if row is None:
            # Classified once, on creation: a later sync must not undo the user's "Not a game / hide".
            row = GOGLibraryItem(
                profile_id=profile_id,
                product_id=product_id,
                source_title=title,
                app_type="game" if _is_game(item) else "other",
                first_seen_at=now,
            )
            db.add(row)
        row.source_title = title
        row.image_url = _image_url(item)
        row.raw_data = raw
        row.last_seen_at = now
    db.flush()
    return current


# ---------------------------------------------------------------------------------------------------
# matching


def match_by_title(db: Session, profile_id: int, title: str) -> IGDBGame | None:
    """A single exact IGDB hit for the title, then for the title without an edition suffix."""
    for variant in title_variants(title):
        game = match_exact_title(db, profile_id, variant)
        if game:
            return game
    return None


def _attach_game(db: Session, profile_id: int, row: GOGLibraryItem, game: IGDBGame, match_method: str) -> None:
    row.igdb_id = game.igdb_id
    row.match_method = match_method
    row.app_type = "dlc" if is_dlc(game) else "game"
    # Owned games land in Owned; an existing card keeps the user's placement.
    ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
    link_dlc_parent(db, game)


def _match_rows(
    db: Session,
    profile_id: int,
    rows: list[GOGLibraryItem],
    counts: dict[str, int],
    beat: Callable[[], None] = lambda: None,
) -> None:
    pending = [row for row in rows if row.igdb_id is None and row.app_type != "other"]
    # 1. GOG product ids that IGDB knows.
    store_map: dict[str, int] = {}
    if pending:
        try:
            store_map = external_game_map(db, profile_id, [row.product_id for row in pending], EXTERNAL_GOG)
        except IGDBError:
            counts["igdb_lookup_errors"] += 1
    for row in pending:
        beat()
        igdb_id = store_map.get(row.product_id)
        if igdb_id is None:
            continue
        try:
            _attach_game(db, profile_id, row, add_game_by_id(db, profile_id, igdb_id), "gog_id")
            counts["matched_by_gog_id"] += 1
            db.commit()
        except IGDBError:
            counts["igdb_lookup_errors"] += 1
    # 2. Exact titles.
    for row in pending:
        beat()
        if row.igdb_id is not None:
            continue
        try:
            game = match_by_title(db, profile_id, row.source_title)
        except IGDBError:
            counts["igdb_lookup_errors"] += 1
            continue
        if game:
            _attach_game(db, profile_id, row, game, "exact_title")
            counts["matched_by_title"] += 1
            db.commit()


# ---------------------------------------------------------------------------------------------------
# sync


def run_sync(db: Session, run_id: int) -> None:
    run = claim_run(db, run_id)
    if not run:
        return
    profile_id = run.profile_id
    beat = heartbeat(db, run_id)
    counts: dict[str, Any] = {
        "gog_items": 0,
        "already_matched": 0,
        "matched_by_gog_id": 0,
        "matched_by_title": 0,
        "igdb_lookup_errors": 0,
        "unmatched": 0,
        "removed": 0,
    }
    try:
        token = _access_token(db, profile_id)
        try:
            products, reported_count = fetch_owned(token)
        except GOGAuthError:
            latest = credentials_for(db, profile_id, "gog")
            if latest.get("access_token") == token:  # not already replaced by a concurrent refresh
                _flag_reconnect(db, profile_id, latest)
            raise
        # Only reconcile once the complete list has been received and validated.
        current = _store_rows(db, profile_id, products)
        counts["gog_items"] = len(current)
        db.commit()

        rows = db.scalars(select(GOGLibraryItem).where(GOGLibraryItem.profile_id == profile_id)).all()
        present = [row for row in rows if row.product_id in current]
        counts["already_matched"] = sum(1 for row in present if row.igdb_id is not None)
        _match_rows(db, profile_id, present, counts, beat)

        # Remove items absent from a complete response. A verified IGDB game/card survives.
        for row in rows:
            if row.product_id not in current:
                db.delete(row)
                counts["removed"] += 1
        db.commit()
        counts["unmatched"] = len(
            db.scalars(
                select(GOGLibraryItem.product_id).where(
                    GOGLibraryItem.profile_id == profile_id,
                    GOGLibraryItem.igdb_id.is_(None),
                    GOGLibraryItem.app_type.in_(["game", "dlc"]),
                )
            ).all()
        )
        counts["other_items"] = len(
            db.scalars(
                select(GOGLibraryItem.product_id).where(
                    GOGLibraryItem.profile_id == profile_id, GOGLibraryItem.app_type == "other"
                )
            ).all()
        )
        run.status = "completed"
        run.summary = {
            **counts,
            "gog_reported_count": reported_count,
            "gog_unique_count": len(current),
            "skipped_sources": [],
        }
        run.finished_at = utcnow()
        db.commit()
    except Exception as exc:
        logger.exception("GOG sync run %s failed", run_id)
        db.rollback()
        run = db.get(SyncRun, run_id)
        if run:
            run.status = "failed"
            run.error_message = (
                str(exc) if isinstance(exc, (IGDBError, GOGError)) else "Sync failed unexpectedly; check server logs."
            )
            run.summary = {**counts, "skipped_sources": []}
            run.finished_at = utcnow()
            db.commit()
