import pytest

from app import nintendo
from probes import nintendo_probe
from tests.fakehttp import Router

SESSION = "session-token-aaaa1111"
ID_TOKEN = "id-token-bbbb2222"
CODE = "code-cccc3333"
DEVICE = "DEVICEID0123456789"
GAME = "0100152000022000"
LINK = f"npf{nintendo.CLIENT_ID}://auth#session_token_code={CODE}&state=x"

DAILY = {
    "dailySummaries": [
        {
            "date": "2026-11-28",
            "players": [
                {
                    "profile": {"playerId": "PLAYER99887766", "nickname": "somebody"},
                    "playedGames": [
                        {"meta": {"applicationId": GAME, "title": "Mario Kart 8 Deluxe"}, "playingTime": 90}
                    ],
                }
            ],
        }
    ]
}
MONTH_LIST = {"available": [{"year": 2026, "month": 10}]}
MONTH = {
    "summary": {
        "overall": {
            "dailyStats": [
                {
                    "date": "2026-10-03",
                    "totalTime": 60,
                    "games": {GAME: {"totalTime": 60}, "01006F8002326000": {"totalTime": 30}},
                }
            ]
        }
    }
}
KNOWN = {
    "parentalControlSetting": {
        "whitelistedApplicationList": [
            {"applicationId": "01006F8002326000", "title": "Animal Crossing", "imageUri": "x"}
        ]
    }
}


def nintendo_router(monkeypatch, token_status=200):
    r = Router(monkeypatch)
    r.on("POST", "/api/session_token", {"session_token": SESSION})
    r.on("POST", "/api/token", {"id_token": ID_TOKEN, "access_token": "ignored-token-dddd"}, status=token_status)
    r.on(
        "GET",
        "/v3/actions/user/fetchOwnedDevices",
        {"ownedDevices": [{"deviceId": DEVICE, "nintendoAccountId": "ACCOUNT12345678"}]},
    )
    r.on("GET", "fetchDailySummaries", DAILY)
    r.on("GET", "fetchLatestMonthlySummary", MONTH_LIST)
    r.on("GET", "fetchMonthlySummary", MONTH)
    r.on("GET", "/v3/actions/parentalControlSetting/fetchParentalControlSetting", KNOWN)
    return r


@pytest.fixture(autouse=True)
def pasted_link(monkeypatch):
    monkeypatch.delenv("NINTENDO_SESSION_TOKEN", raising=False)
    monkeypatch.setattr(nintendo_probe.getpass, "getpass", lambda prompt="": LINK)


def test_probe_passes_and_prints_no_secrets(monkeypatch, capsys):
    router = nintendo_router(monkeypatch)
    assert nintendo_probe.main([]) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out
    assert "Mario Kart 8 Deluxe" in out and "2h30m" in out and "last played 2026-11-28" in out
    assert "Animal Crossing" in out and "first 2026-10-03" in out
    assert "owned library" in out
    for secret in (SESSION, ID_TOKEN, CODE, DEVICE, "ACCOUNT12345678", "PLAYER99887766", "ignored-token-dddd"):
        assert secret not in out
    assert any(headers["headers"]["Authorization"] == f"Bearer {ID_TOKEN}" for _, _, headers in router.calls[-1:])


def test_login_steps_print_before_the_prompt(monkeypatch, capsys):
    nintendo_router(monkeypatch)
    seen = {}
    monkeypatch.setattr(
        nintendo_probe.getpass, "getpass", lambda prompt="": seen.setdefault("out", capsys.readouterr().out) and LINK
    )
    nintendo_probe.main([])
    assert "accounts.nintendo.com/connect/1.0.0/authorize" in seen["out"]
    assert "Select this account" in seen["out"]


def test_session_token_from_the_env_skips_the_login(monkeypatch, capsys):
    monkeypatch.setenv("NINTENDO_SESSION_TOKEN", SESSION)
    monkeypatch.setattr(nintendo_probe.getpass, "getpass", lambda prompt="": pytest.fail("asked for a link"))
    router = nintendo_router(monkeypatch)
    assert nintendo_probe.main([]) == 0
    assert SESSION not in capsys.readouterr().out
    assert not any(url.endswith("/api/session_token") for _, url, _ in router.calls)


def test_token_exchange_failure_is_reported(monkeypatch, capsys):
    router = nintendo_router(monkeypatch)
    router.routes[0] = ("POST", "/api/session_token", ({"error": "invalid_grant"}, 400))
    assert nintendo_probe.main([]) == 1
    out = capsys.readouterr().out
    assert "FAIL  exchange the code for a session token" in out and "HTTP 400" in out
    assert CODE not in out


def test_rejected_session_token_asks_to_link_again(monkeypatch, capsys):
    nintendo_router(monkeypatch, token_status=400)
    assert nintendo_probe.main([]) == 1
    assert "link the account again" in capsys.readouterr().out


def test_session_token_is_printed_only_when_asked(monkeypatch, capsys):
    nintendo_router(monkeypatch)
    nintendo_probe.main([])
    assert SESSION not in capsys.readouterr().out
    nintendo_probe.main(["--print-session-token"])
    out = capsys.readouterr().out
    assert SESSION in out and "WARNING" in out and ID_TOKEN not in out


def test_pasted_link_without_a_code_fails(monkeypatch, capsys):
    nintendo_router(monkeypatch)
    monkeypatch.setattr(nintendo_probe.getpass, "getpass", lambda prompt="": "https://example.com")
    assert nintendo_probe.main([]) == 1
    assert "session_token_code" in capsys.readouterr().out


def test_login_request_has_a_matching_challenge():
    url, verifier = nintendo.login_request()
    assert nintendo.REDIRECT_URI.replace("://", "%3A%2F%2F") in url
    assert "session_token_code_challenge_method=S256" in url and verifier not in url


def test_no_linked_console_is_explained(monkeypatch, capsys):
    router = nintendo_router(monkeypatch)
    router.routes[2] = ("GET", "/v3/actions/user/fetchOwnedDevices", ({"detail": "not found"}, 404))
    assert nintendo_probe.main([]) == 1
    assert "Parental Controls app; pair one there first" in capsys.readouterr().out
