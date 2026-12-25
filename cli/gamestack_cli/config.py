import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from . import CliError

DEFAULT_SERVER = "https://gamestack.biook.me"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in DEFAULT_PORTS or not parts.hostname or parts.username or parts.password:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    suffix = "" if port in (None, DEFAULT_PORTS[parts.scheme]) else f":{port}"
    return f"{parts.scheme}://{host}{suffix}"


def is_loopback(origin: str) -> bool:
    try:
        return urlsplit(origin).hostname in LOOPBACK_HOSTS
    except ValueError:
        return False


def server_origin(value: str) -> str:
    text = value.strip()
    if "://" not in text:
        scheme = "http" if is_loopback(f"//{text}") else "https"
        text = f"{scheme}://{text}"
    origin = origin_of(text)
    if origin is None:
        raise CliError(f"'{value}' is not a server address.")
    if origin.startswith("http://") and not is_loopback(origin):
        raise CliError("Use https for a server that is not on this computer.")
    return origin


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "gamestack" / "config.json"


def remembered_server() -> str | None:
    try:
        return json.loads(config_path().read_text(encoding="utf-8")).get("server")
    except (OSError, ValueError, AttributeError):
        return None


def remember_server(origin: str) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"server": origin}) + "\n", encoding="utf-8")


def chosen_server(option: str | None) -> str:
    return server_origin(option or os.environ.get("GAMESTACK_SERVER") or remembered_server() or DEFAULT_SERVER)
