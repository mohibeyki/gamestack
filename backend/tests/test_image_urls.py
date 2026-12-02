"""Image URLs leave the API only when they are https on an allowed host, whatever is stored."""

from datetime import datetime, timezone

import pytest

from app.models import Achievement, GOGLibraryItem, IGDBGame, PSNLibraryItem, SteamLibraryItem
from app.util import https_url
from tests.helpers import add_card, make_profile

GOOD = "https://images.igdb.com/ok.jpg"
BAD = (
    "http://evil.example/plain.jpg",
    "ftp://images.igdb.com/x.jpg",
    "https://evil.example/x.png",
    "https://images.igdb.com.evil.example/x.jpg",
)


def urls(node, found=None):
    """Every value under a key ending in `_url` (not avatars) anywhere in a response."""
    found = [] if found is None else found
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith("_url") and key != "avatar_url":
                found.append(value)
            else:
                urls(value, found)
    elif isinstance(node, list):
        for item in node:
            urls(item, found)
    return found


def seed(db, cover, image, icon):
    profile, (backlog, done) = make_profile(db)
    add_card(db, profile, backlog, 1, "Alpha", finish_date=None)
    db.get(IGDBGame, 1).cover_url = cover
    db.add(SteamLibraryItem(profile_id=profile.id, app_id="10", source_title="Alpha", igdb_id=1, playtime_forever=60))
    db.add(
        PSNLibraryItem(
            profile_id=profile.id, title_id="p1", source_title="Alpha", igdb_id=1, playtime_forever=30, image_url=image
        )
    )
    db.add(GOGLibraryItem(profile_id=profile.id, product_id="g1", source_title="Alpha", igdb_id=1, image_url=image))
    db.add(PSNLibraryItem(profile_id=profile.id, title_id="p2", source_title="Loose", image_url=image))
    db.add(GOGLibraryItem(profile_id=profile.id, product_id="g2", source_title="Loose", image_url=image))
    when = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)
    db.add(
        Achievement(
            profile_id=profile.id,
            store="steam",
            item_key="10",
            game_key="10",
            achievement_id="a",
            name="A",
            earned=True,
            earned_at=when,
            icon_url=icon,
            icon_locked_url=icon,
        )  # fmt: skip
    )
    db.commit()


ENDPOINTS = (
    "/api/v1/board",
    "/api/v1/games/1",
    "/api/v1/games/1/achievements",
    "/api/v1/achievements/recent",
    "/api/v1/stats",
    "/api/v1/sync/psn/items",
    "/api/v1/sync/gog/items",
    "/api/v1/sync/psn/items?unmatched=1",
    "/api/v1/export.json",
)


@pytest.mark.parametrize("bad", BAD)
def test_disallowed_image_urls_come_back_null_in_every_response(client, session_factory, bad):
    with session_factory() as db:
        seed(db, bad, bad, bad)
    for path in ENDPOINTS:
        response = client.get(path)
        assert response.status_code == 200, path
        found = urls(response.json())
        assert found and set(found) == {None}, (path, found)  # the fields are there, and all empty


def test_allowed_image_urls_pass_through(client, session_factory):
    psn_url = "https://image.api.playstation.com/p.png"
    with session_factory() as db:
        seed(db, GOOD, psn_url, "https://cdn.steamstatic.com/i.jpg")
    seen = {path: [u for u in urls(client.get(path).json()) if u] for path in ENDPOINTS}
    assert GOOD in seen["/api/v1/board"] and psn_url in seen["/api/v1/board"]
    assert GOOD in seen["/api/v1/games/1"]
    assert seen["/api/v1/games/1/achievements"].count("https://cdn.steamstatic.com/i.jpg") == 2
    assert "https://cdn.steamstatic.com/i.jpg" in seen["/api/v1/achievements/recent"]
    assert psn_url in seen["/api/v1/sync/psn/items"] and psn_url in seen["/api/v1/sync/gog/items"]


def test_real_provider_hosts_are_allowed():
    for url in (
        "https://cdn.steamstatic.com/steamcommunity/public/images/apps/10/a.jpg",
        "https://cdn.fastly.steamstatic.com/steamcommunity/public/images/apps/10/a.jpg",
        "https://steamcdn-a.akamaihd.net/steamcommunity/public/images/apps/10/a.jpg",
        "https://psnobj.prod.dl.playstation.net/psnobj/NPWR/trophy.png",
        "https://image.api.playstation.com/trophy/np/x.png",
        "https://images-1.gog.com/x.jpg",
        "https://images.gog-statics.com/x.jpg",
        "https://images.igdb.com/igdb/image/upload/t_cover_big/a.jpg",
    ):
        assert https_url(url) == url
    assert https_url("//images.igdb.com/a.jpg") == "https://images.igdb.com/a.jpg"
    assert https_url("http://images.igdb.com/a.jpg") == "https://images.igdb.com/a.jpg"  # older data said http
    assert https_url("HTTP://steamcdn-a.akamaihd.net/i.jpg") == "https://steamcdn-a.akamaihd.net/i.jpg"


def test_a_url_longer_than_its_column_is_dropped():
    from app.util import AVATAR_URL_LENGTH, IMAGE_URL_LENGTH

    assert (IMAGE_URL_LENGTH, AVATAR_URL_LENGTH) == (1000, 500)
    prefix = "https://images.igdb.com/"
    assert https_url(prefix + "a" * (IMAGE_URL_LENGTH - len(prefix))) is not None
    assert https_url(prefix + "a" * (IMAGE_URL_LENGTH - len(prefix) + 1)) is None
    assert https_url(prefix + "a" * (AVATAR_URL_LENGTH - len(prefix) + 1), AVATAR_URL_LENGTH) is None


def test_link_connection_cuts_names_to_their_column(factory):
    from app.integrations import link_connection
    from app.models import GogAccount, NintendoAccount, PsnAccount, User

    with factory() as db:
        user = User(display_name="A")
        db.add(user)
        db.flush()
        for model, key, field in (
            (PsnAccount, "psn_account_id", "online_id"),
            (GogAccount, "gog_user_id", "username"),
            (NintendoAccount, "nintendo_account_id", "nickname"),
        ):
            link_connection(db, model, key, user.id, "1", {field: "n" * 150}, RuntimeError())
            assert getattr(db.query(model).one(), field) == "n" * 100
