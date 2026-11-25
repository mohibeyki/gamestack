"""Small helpers shared by the stores, IGDB and the API."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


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


def https_url(url: Any) -> Any:
    """IGDB and GOG list some image URLs protocol-relative (`//host/path`)."""
    return "https:" + url if isinstance(url, str) and url.startswith("//") else url


def parse_time(value: Any) -> datetime | None:
    """A stored ISO 8601 timestamp (a trailing Z is fine) as an aware datetime; None when empty or unreadable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
