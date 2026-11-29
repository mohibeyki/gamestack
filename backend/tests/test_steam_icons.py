"""Steam achievement icons: the legacy `/steamcommunity/public/images/` path is rewritten to the one the CDN serves."""

import pytest
from sqlalchemy import select

from app import steam
from app.models import Achievement
from app.util import IMAGE_HOSTS, STEAM_IMAGE_BASE, https_url, image_host_allowed, steam_image_url
from tests.helpers import ach, new_profile, put, seed_library, t

NEW = "https://shared.fastly.steamstatic.com/community_assets/images/apps/4348910/39c78c85e61b55c71b5dcd518f9ff06e5515b823.jpg"
LEGACY_PATH = "/steamcommunity/public/images/apps/4348910/39c78c85e61b55c71b5dcd518f9ff06e5515b823.jpg"


@pytest.mark.parametrize(
    "host",
    [
        "steamcdn-a.akamaihd.net",
        "cdn.akamai.steamstatic.com",
        "cdn.fastly.steamstatic.com",
        "cdn.cloudflare.steamstatic.com",
        "shared.fastly.steamstatic.com",
        "media.steampowered.steamstatic.com",
    ],
)
def test_every_steam_cdn_host_with_the_legacy_path_is_rewritten(host):
    assert steam_image_url(f"https://{host}{LEGACY_PATH}") == NEW
    assert steam_image_url(f"http://{host}{LEGACY_PATH}") == NEW
    assert steam_image_url(f"//{host}{LEGACY_PATH}") == NEW


@pytest.mark.parametrize(
    "value",
    [
        NEW,
        None,
        "",
        42,
        "https://avatars.steamstatic.com/abc_full.jpg",
        f"https://evil.example{LEGACY_PATH}",
        f"https://steamstatic.com.evil.example{LEGACY_PATH}",
        "https://steamcdn-a.akamaihd.net/steamcommunity/public/images/clans/1/x.jpg",
        "https://steamcdn-a.akamaihd.net/steamcommunity/public/images/apps/abc/x.jpg",
        "https://steamcdn-a.akamaihd.net/steamcommunity/public/images/apps/1/a/b.jpg",
        "https://psnobj.prod.dl.playstation.net/p.png",
    ],
)
def test_other_values_are_left_alone(value):
    assert steam_image_url(value) == value


def test_the_new_host_passes_the_image_allowlist():
    assert image_host_allowed("shared.fastly.steamstatic.com") and "*.steamstatic.com" in IMAGE_HOSTS
    assert https_url(NEW) == NEW and NEW.startswith(STEAM_IMAGE_BASE)


def legacy(name):
    return {"icon_url": f"https://steamcdn-a.akamaihd.net{LEGACY_PATH.replace('39c', name)}",
            "icon_locked_url": f"https://cdn.cloudflare.steamstatic.com{LEGACY_PATH.replace('39c', name)}"}  # fmt: skip


def test_saving_rewrites_the_icons(client, factory):
    pid, _ = new_profile(client)
    seed_library(factory, pid)
    put(factory, pid, [ach("a", "A", **legacy("aaa"))])
    with factory() as db:
        row = db.scalars(select(Achievement)).one()
        assert row.icon_url == row.icon_locked_url == NEW.replace("39c", "aaa")


def test_stored_legacy_rows_are_served_on_the_new_path_without_a_migration(client, factory):
    pid, h = new_profile(client)
    seed_library(factory, pid)
    put(factory, pid, [ach("a", "A", earned=True, at=t(3)), ach("b", "B", earned=False)])
    with factory() as db:  # rows written before the fix keep the legacy URL
        for row in db.scalars(select(Achievement)):
            row.icon_url = f"https://steamcdn-a.akamaihd.net{LEGACY_PATH}"
            row.icon_locked_url = f"https://cdn.fastly.steamstatic.com{LEGACY_PATH}"
        db.commit()
    [store] = client.get("/api/v1/games/500/achievements", headers=h).json()["stores"]
    for entry in store["achievements"]:
        assert entry["icon_url"] == NEW and entry["icon_locked_url"] == NEW
    assert client.get("/api/v1/achievements/recent", headers=h).json()["unlocks"][0]["icon_url"] == NEW
    stats = client.get("/api/v1/stats", headers=h).json()["achievements"]
    assert stats["rarest"] == [] or all(r["icon_url"] == NEW for r in stats["rarest"])


def test_the_schema_fetch_rewrites_the_definitions(monkeypatch):
    schema = {"game": {"availableGameStats": {"achievements": [
        {"name": "A", "displayName": "A", "icon": f"https://steamcdn-a.akamaihd.net{LEGACY_PATH}",
         "icongray": f"https://steamcdn-a.akamaihd.net{LEGACY_PATH}"}]}}}  # fmt: skip
    monkeypatch.setattr(steam, "_steam_get", lambda path, params: schema if "Schema" in path else {})
    [definition] = steam.fetch_schema({"api_key": "x"}, "4348910")
    assert definition["icon_url"] == NEW and definition["icon_locked_url"] == NEW
