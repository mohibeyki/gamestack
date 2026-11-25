import httpx
import pytest
from fakehttp import Router

from probes import steam_probe

KEY = "ABCDEF1234567890ABCDEF1234567890"
STEAM_ID = "76561198000000042"


def ach(name, got):
    return {"apiname": name, "achieved": int(got), "unlocktime": 1700000000 if got else 0}


def schema(host="cdn.fastly.steamstatic.com"):
    return {
        "game": {
            "availableGameStats": {
                "achievements": [
                    {"name": "A", "displayName": "A", "icon": f"https://{host}/a.jpg", "icongray": f"https://{host}/ag.jpg", "hidden": 0, "description": "d"},
                    {"name": "B", "displayName": "B", "icon": f"https://{host}/b.jpg", "icongray": f"https://{host}/bg.jpg", "hidden": 1},
                ]
            }
        }
    }  # fmt: skip


@pytest.fixture
def router(monkeypatch):
    r = Router(monkeypatch)
    r.on("GET", "GetOwnedGames", {"response": {"game_count": 2, "games": [
        {"appid": 10, "name": "With", "playtime_forever": 500}, {"appid": 20, "name": "Without", "playtime_forever": 5}]}})  # fmt: skip

    def player(kwargs):
        app = str(kwargs["params"]["appid"])
        if app == "10":
            return {"playerstats": {"success": True, "achievements": [ach("A", 1), ach("B", 0)]}}
        return {"playerstats": {"error": "Requested app has no stats", "success": False}}

    r.on(
        "GET",
        "GetPlayerAchievements",
        lambda kw: httpx.Response(200 if str(kw["params"]["appid"]) == "10" else 400, json=player(kw)),
    )
    r.on("GET", "GetSchemaForGame", schema())
    r.on(
        "GET",
        "GetGlobalAchievementPercentagesForApp",
        {"achievementpercentages": {"achievements": [{"name": "A", "percent": 50.5}, {"name": "B", "percent": 3.2}]}},
    )
    r.on("GET", "GetWishlist", {"response": {"items": [{"appid": 7, "priority": 1, "date_added": 1}]}})
    return r


def run(*extra):
    return steam_probe.main(["--steamid", STEAM_ID, "--key", KEY, *extra])


def test_all_pass_and_nothing_secret_is_printed(router, capsys, tmp_path):
    assert run("--save", str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert KEY not in out and STEAM_ID not in out
    assert "FAIL" not in out
    assert "game without stats: treated as 'no achievements'" in out
    assert "Requested app has no stats" in out
    for path in tmp_path.glob("*.json"):
        text = path.read_text()
        assert KEY not in text and STEAM_ID not in text
    assert {p.name for p in tmp_path.glob("*.json")} >= {"owned_games.json", "schema.json", "wishlist.json"}


def test_icon_host_outside_the_csp_fails(router, capsys):
    router.routes = [r for r in router.routes if "GetSchemaForGame" not in r[1]]
    router.on("GET", "GetSchemaForGame", schema(host="evil.example.com"))
    assert run() == 1
    assert "evil.example.com" in capsys.readouterr().out


def test_private_profile_is_reported_and_exit_is_nonzero(router, capsys):
    router.routes = [r for r in router.routes if "GetOwnedGames" not in r[1]]
    router.on("GET", "GetOwnedGames", {"response": {}})
    assert run() == 1
    assert "private" in capsys.readouterr().out


def test_unknown_no_stats_message_is_a_failure(router, capsys):
    router.routes = [r for r in router.routes if "GetPlayerAchievements" not in r[1]]
    router.on("GET", "GetPlayerAchievements", {"playerstats": {"error": "Something new"}}, status=500)
    assert run("--app", "20") == 1


def test_needs_credentials(monkeypatch, capsys):
    monkeypatch.delenv("STEAM_ID", raising=False)
    monkeypatch.delenv("STEAM_API_KEY", raising=False)
    assert steam_probe.main([]) == 2


def test_classify():
    r = httpx.Response(403, json={"playerstats": {"error": "Profile is not public"}})
    assert steam_probe.classify_achievements(r, r.json())[0] == "private"


def test_a_steam_error_from_the_app_code_is_a_fail_line_not_a_traceback(router, capsys, monkeypatch):
    from app import steam

    def boom(*a, **k):
        raise steam.SteamError("boom")

    monkeypatch.setattr(steam, "fetch_player_achievements", boom)
    assert run() == 1
    out = capsys.readouterr().out
    assert "FAIL" in out and "SteamError: boom" in out
