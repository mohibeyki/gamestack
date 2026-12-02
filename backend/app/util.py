"""Small helpers shared by the stores, IGDB and the API."""

from __future__ import annotations

import base64
import hashlib
import re
import traceback
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from .models import PSNLibraryItem, User

# Image CDNs the pages may load from. The Content-Security-Policy img-src (main.py) is built from this list and
# stored cover URLs are checked against it, so a URL that is stored can always be shown. `*.` matches subdomains.
IMAGE_HOSTS = (
    "images.igdb.com",
    "image.api.playstation.com",
    "*.playstation.net",
    "*.gog.com",
    "images.gog-statics.com",
    "*.gog-statics.com",
    "*.steamstatic.com",
    "*.akamaihd.net",
    "cdn.discordapp.com",
    "store-images.s-microsoft.com",
    "*.xboxlive.com",
)

_KEY_PARAM = re.compile(r"(?i)\b((?:api[_-]?)?key=)[^&\s\"')>]+")


def scrub_secrets(text: str) -> str:
    """Hide `key=<value>` query parameters (the Steam Web API key is in the URL) in text that is logged or stored."""
    return _KEY_PARAM.sub(r"\1<redacted>", text)


def format_exception_scrubbed() -> str:
    """The traceback of the exception being handled, chained causes included, with secrets in it hidden."""
    return scrub_secrets(traceback.format_exc())


def column_length(column: Any) -> int:
    return column.type.length


IMAGE_URL_LENGTH = column_length(PSNLibraryItem.image_url)
AVATAR_URL_LENGTH = column_length(User.avatar_url)


def clip(value: Any, length: int) -> str | None:
    """`str(value)` cut to a column's length; None for an empty value."""
    return str(value)[:length] if value else None


def from_timestamp(value: Any) -> datetime | None:
    """A positive unix timestamp (seconds) as a UTC datetime; None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc)
    except (ValueError, OSError, OverflowError):
        return None


def split_list(value: str | None) -> list[str]:
    """The parts of a stored comma-separated list, without empty ones."""
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def image_host_allowed(host: str) -> bool:
    return any(host.endswith(allowed[1:]) if allowed.startswith("*.") else host == allowed for allowed in IMAGE_HOSTS)


def https_url(url: Any, limit: int = IMAGE_URL_LENGTH) -> str | None:
    """An image URL to store or serve: https on one of IMAGE_HOSTS and at most `limit` long, else None.
    `//host/path` and http are upgraded."""
    if not isinstance(url, str):
        return None
    if url.startswith("//"):
        url = "https:" + url
    elif url[:7].lower() == "http://":
        url = "https://" + url[7:]  # every allowed host serves https; older store data may still say http
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or not host or parts.username or parts.password or port not in (None, 443):
        return None
    return url if len(url) <= limit and image_host_allowed(host.lower()) else None


# Steam achievement icons: the API still hands out the legacy path, which the CDNs no longer serve.
_STEAM_LEGACY_IMAGE = re.compile(
    r"^(?:https?:)?//[a-z0-9.-]+\.(?:steamstatic\.com|akamaihd\.net)/steamcommunity/public/images/apps/(\d+/[^/?#]+)$",
    re.IGNORECASE,
)
STEAM_IMAGE_BASE = "https://shared.fastly.steamstatic.com/community_assets/images/apps/"


def steam_image_url(url: Any) -> Any:
    """A Steam community image URL (`https://<steam cdn host>/steamcommunity/public/images/apps/<appid>/<file>`)
    on the path the CDN serves today; any other value comes back unchanged."""
    if isinstance(url, str) and (match := _STEAM_LEGACY_IMAGE.match(url.strip())):
        return STEAM_IMAGE_BASE + match.group(1)
    return url


def parse_time(value: Any) -> datetime | None:
    """A stored ISO 8601 timestamp (a trailing Z is fine) as an aware datetime; None when empty or unreadable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def pkce_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
