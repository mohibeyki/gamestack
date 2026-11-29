from fastapi.testclient import TestClient

from app import main
from app.util import IMAGE_HOSTS, https_url


def test_headers_on_every_answer(client):
    headers = client.get("/api/v1/health").headers
    csp = headers["content-security-policy"]
    for directive in ("object-src 'none'", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'none'"):
        assert directive in csp
    assert headers["cross-origin-opener-policy"] == "same-origin"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert "camera=()" in headers["permissions-policy"]
    assert "strict-transport-security" not in headers  # plain http


def test_csp_img_src_comes_from_the_shared_host_list(client):
    csp = client.get("/api/v1/health").headers["content-security-policy"]
    img = next(part for part in csp.split("; ") if part.startswith("img-src"))
    assert img.split() == ["img-src", "'self'", *(f"https://{h}" for h in IMAGE_HOSTS), "data:"]


def test_hsts_only_over_https_or_when_enabled(factory, settings_env):
    with TestClient(main.app, base_url="https://localhost") as secure:
        assert secure.get("/api/v1/health").headers["strict-transport-security"] == "max-age=31536000"
    with TestClient(main.app, base_url="http://localhost") as plain:
        assert "strict-transport-security" not in plain.get("/api/v1/health").headers
        settings_env(gamestack_hsts="true")
        assert plain.get("/api/v1/health").headers["strict-transport-security"] == "max-age=31536000"


def test_login_link_still_redirects_to_discord(client, settings_env):
    # The sign-in is a plain navigation (a link and a 302), which form-action does not restrict.
    settings_env(
        gamestack_auth="accounts",
        discord_client_id="id",
        discord_client_secret="secret",
        gamestack_public_origin="http://localhost",
    )
    answer = client.get("/api/auth/discord/login", follow_redirects=False)
    assert answer.status_code == 302 and answer.headers["location"].startswith("https://discord.com/")


def test_cover_urls_only_from_known_image_hosts():
    ok = [
        "https://images.igdb.com/igdb/image/upload/t_thumb/a.jpg",
        "//images.igdb.com/igdb/image/upload/t_thumb/a.jpg",
        "https://images.gog-statics.com/x.jpg",
        "https://images-1.gog.com/x",
        "https://shared.akamaihd.net/a/b.jpg",
        "https://cdn.discordapp.com/avatars/1/2.png",
        "https://IMAGES.IGDB.COM/a.jpg",
        "http://images.igdb.com/a.jpg",  # upgraded to https
    ]
    bad = [
        "http://evil.example/a.jpg",
        "https://evil.example/a.jpg",
        "https://images.igdb.com.evil.example/a.jpg",
        "https://evilgog.com/a.jpg",
        "https://gog.com/a.jpg",  # *.gog.com does not cover the bare domain
        "https://images.igdb.com@evil.example/a.jpg",
        "https://images.igdb.com:8443/a.jpg",
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "//evil.example/a.jpg",
        "",
        None,
        42,
    ]
    assert [https_url(u) is not None for u in ok] == [True] * len(ok)
    assert https_url("//images.igdb.com/x.jpg") == "https://images.igdb.com/x.jpg"
    assert [https_url(u) for u in bad] == [None] * len(bad)
