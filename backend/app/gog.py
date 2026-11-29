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
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .board import ensure_card, link_item
from .config import get_settings
from .igdb import (
    EXTERNAL_GOG,
    IGDBError,
    games_for_store_ids,
)
from .integrations import (
    GOG_CLIENT_ID,
    credentials_for,
    delete_credentials,
    gog_redirect_uri,
    gog_status,
    link_connection,
    profile_user_id,
    save_credentials,
)
from .matching import match_by_title
from .models import GogAccount, GOGLibraryItem, IGDBGame, utcnow
from .oauth import access_token, refresh_name
from .runs import count_rows, progress_stage, progress_step, remove_absent, run_job, unmatched_games
from .util import https_url

logger = logging.getLogger(__name__)

# The GOG Galaxy client's own OAuth client. These are public values, published in every open-source GOG
# client (lgogdownloader, Heroic, gogdl, minigalaxy), not a secret of this project.
CLIENT_ID = GOG_CLIENT_ID
CLIENT_SECRET = "9d85c43b1482497dbbce61f6e4aa173a433796eeae2ca8c5f6129f2dc4de46d9"
MAX_PAGES = 100
ALREADY_LINKED = "This GOG account is already connected to another Gamestack account"
EXPIRED = "Your GOG sign-in has expired. Reconnect GOG in the Sync tab."


class GOGError(RuntimeError):
    """A message that is safe to show to the user."""


class GOGLinkConflict(GOGError):
    """The GOG account belongs to another Gamestack account."""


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


def link_account(db: Session, user_id: int, gog_user_id: str, username: str | None) -> None:
    """Point the user's single GOG link at this account (no commit). A GOG account of another user is refused."""
    link_connection(
        db,
        GogAccount,
        "gog_user_id",
        user_id,
        gog_user_id,
        {"username": username or ""},
        GOGLinkConflict(ALREADY_LINKED),
    )


def connect(db: Session, profile_id: int, code: str) -> dict[str, Any]:
    """Exchange a login code for tokens and store them, and record which GOG account it is for the profile's user.
    The code itself is never kept. Without a user (GAMESTACK_AUTH=none) there is nothing to link."""
    payload = _token_payload(_exchange_code(code), None)
    payload["username"] = _fetch_username(payload["access_token"])
    user_id = profile_user_id(db, profile_id)
    try:
        if user_id is not None:
            if not payload["user_id"]:
                raise GOGError("Could not read your GOG account. Try again in a moment.")
            link_account(db, user_id, payload["user_id"], payload["username"])
        save_credentials(db, profile_id, "gog", payload, commit=False)
        db.commit()
    except IntegrityError as exc:  # another account linked the same GOG account in between
        db.rollback()
        raise GOGLinkConflict(ALREADY_LINKED) from exc
    except Exception:
        db.rollback()
        raise
    return {"configured": True, "username": payload["username"]}


def disconnect(db: Session, profile_id: int) -> None:
    """Forget the stored sign-in and the account link together."""
    user_id = profile_user_id(db, profile_id)
    if user_id is not None:
        db.execute(delete(GogAccount).where(GogAccount.user_id == user_id))
    delete_credentials(db, profile_id, "gog", commit=False)
    db.commit()


def _link_known_account(db: Session, profile_id: int, creds: dict[str, Any]) -> None:
    """A connection made before accounts were linked gets its link once a sign-in works and the id is known.
    Best effort: a GOG account that another user holds is left alone and the sync carries on."""
    user_id = profile_user_id(db, profile_id)
    gog_user_id = creds.get("user_id")
    if user_id is None or not gog_user_id or db.scalar(select(GogAccount.id).where(GogAccount.user_id == user_id)):
        return
    try:
        link_account(db, user_id, gog_user_id, creds.get("username"))
        db.commit()
    except (GOGLinkConflict, IntegrityError):
        db.rollback()


def _access_token(db: Session, profile_id: int) -> str:
    """A valid access token, refreshing (and persisting the new tokens) shortly before it expires."""
    creds = credentials_for(db, profile_id, "gog")
    if not gog_status(creds)["configured"]:
        raise GOGError("Connect GOG first")

    def refresh(stored: dict[str, Any]) -> dict[str, Any]:
        body = _token_request({"grant_type": "refresh_token", "refresh_token": stored["refresh_token"]})
        payload = _token_payload(body, stored.get("username"))
        payload["user_id"] = payload["user_id"] or stored.get("user_id", "")
        return payload

    token = access_token(db, profile_id, "gog", creds, refresh, GOGAuthError)
    _link_known_account(db, profile_id, credentials_for(db, profile_id, "gog"))
    return token


def test_connection(db: Session, profile_id: int) -> dict[str, Any]:
    token = _access_token(db, profile_id)
    return {"connected": True, "username": refresh_name(db, profile_id, "gog", "username", token, _fetch_username)}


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
    base = https_url(image)
    return base + "_product_card_v2_thumbnail_271.jpg" if base else None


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


def _match_rows(
    db: Session,
    profile_id: int,
    rows: list[GOGLibraryItem],
    counts: dict[str, int],
) -> None:
    pending = [row for row in rows if row.igdb_id is None and row.app_type != "other"]
    progress_stage("Matching games")
    # 1. GOG product ids that IGDB knows.
    games: dict[str, IGDBGame] = {}
    try:
        games = games_for_store_ids(db, profile_id, [row.product_id for row in pending], EXTERNAL_GOG)
    except IGDBError:
        counts["igdb_lookup_errors"] += 1
    for row in pending:
        game = games.get(row.product_id)
        if game is not None:
            link_item(db, row, game, "gog_id")
            ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
            counts["matched_by_gog_id"] += 1
            db.commit()
    # 2. Exact titles.
    progress_stage("Matching titles", len(pending))
    for number, row in enumerate(pending):
        progress_step(number)
        if row.igdb_id is not None:
            continue
        try:
            game, _method = match_by_title(db, profile_id, row.source_title)
        except IGDBError:
            counts["igdb_lookup_errors"] += 1
            continue
        if game:
            link_item(db, row, game, "exact_title")
            ensure_card(db, profile_id, game, default_column="owned", promote_wishlist=True)
            counts["matched_by_title"] += 1
            db.commit()


# ---------------------------------------------------------------------------------------------------
# sync


def run_sync(db: Session, run_id: int) -> None:
    defaults = dict.fromkeys(
        (
            "gog_items",
            "already_matched",
            "matched_by_gog_id",
            "matched_by_title",
            "igdb_lookup_errors",
            "unmatched",
            "removed",
        ),
        0,
    )
    run_job(db, run_id, (IGDBError, GOGError), defaults, lambda *args: _sync(db, *args))


def _sync(
    db: Session,
    profile_id: int,
    counts: dict[str, Any],
    _skipped: list[dict[str, str]],
) -> dict[str, Any]:
    progress_stage("Reading your library")
    products, reported_count = fetch_owned(_access_token(db, profile_id))
    # Only reconcile once the complete list has been received and validated.
    current = _store_rows(db, profile_id, products)
    counts["gog_items"] = len(current)
    db.commit()

    rows = db.scalars(select(GOGLibraryItem).where(GOGLibraryItem.profile_id == profile_id)).all()
    present = [row for row in rows if row.product_id in current]
    counts["already_matched"] = sum(1 for row in present if row.igdb_id is not None)
    _match_rows(db, profile_id, present, counts)

    # Remove items absent from a complete response. A verified IGDB game/card survives.
    counts["removed"] = remove_absent(
        db, profile_id, "gog", "product_id", rows, lambda row: row.product_id not in current
    )
    counts["unmatched"] = count_rows(db, GOGLibraryItem, profile_id, unmatched_games(GOGLibraryItem))
    counts["other_items"] = count_rows(db, GOGLibraryItem, profile_id, GOGLibraryItem.app_type == "other")
    return {"gog_reported_count": reported_count, "gog_unique_count": len(current)}
