import pytest

from probes import xbox_probe
from tests.fakes import (
    GAMERTAG,
    USER_HASH,
    XBOX_CODE,
    XBOX_REDIRECT,
    XUID,
    FakeXbox,
    xbox_legacy_achievement,
    xbox_one_achievement,
    xbox_title,
)

STATE = "state-aaaa1111"
SECRET = "azure-secret-zzzz"
HALO = "219630713"
FABLE = "1297290392"
LINK = f"{XBOX_REDIRECT}?code={XBOX_CODE}&state={STATE}"


@pytest.fixture(autouse=True)
def azure_app(settings_env, monkeypatch):
    settings_env(xbox_client_id="azure-id", xbox_client_secret=SECRET)
    monkeypatch.setattr(xbox_probe.secrets, "token_urlsafe", lambda n: STATE)
    monkeypatch.setattr(xbox_probe.getpass, "getpass", lambda prompt="": LINK)


@pytest.fixture
def fake(monkeypatch):
    fake = FakeXbox(monkeypatch)
    fake.titles = [
        xbox_title(HALO, "Halo 5: Guardians", total=1000, current=2),
        xbox_title(FABLE, "Fable II", devices=("Xbox360",), total=400, current=1),
        xbox_title("55", "Netflix", kind="App"),
    ]
    fake.achievements = {
        HALO: [
            xbox_one_achievement(1, "On My Mark", earned_at="2026-11-01T12:00:00.0000000Z", rarity=0.47),
            xbox_one_achievement(2, "Hidden One", secret=True, rarity=3.5),
        ],
        FABLE: [xbox_legacy_achievement(7, "Good Hero", earned_at="2014-04-12T14:05:02.0000000Z")],
    }
    fake.minutes = {f"scid-{HALO}": 1220}
    return fake


def test_probe_passes_and_prints_no_secrets(fake, capsys):
    assert xbox_probe.main([]) == 0
    out = capsys.readouterr().out
    assert "FAIL" not in out
    assert "Halo 5: Guardians" in out and "2 in total, 1 earned, Xbox One/Series endpoint" in out
    assert "PASS  rarity present" in out and "1220 minute(s)" in out and "owned library" in out
    assert "PASS  achievement icons: image hosts allowed by the CSP" in out
    for secret in (
        XBOX_CODE, XUID, USER_HASH, GAMERTAG, SECRET, "access-1", "refresh-1", "access-2", "refresh-2", "xsts-token-bbbb",
    ):  # fmt: skip
        assert secret not in out
    titlehub = next(kw for _, url, kw in fake.calls if "titlehub" in url)
    assert titlehub["headers"]["Authorization"] == f"XBL3.0 x={USER_HASH};xsts-token-bbbb"
    assert titlehub["params"]["maxItems"] == xbox_probe.xbox.HISTORY_LIMIT
    assert "detail" in next(url for _, url, _ in fake.calls if "titlehub" in url)


def test_the_login_link_prints_before_the_prompt(fake, capsys, monkeypatch):
    seen = {}
    monkeypatch.setattr(
        xbox_probe.getpass, "getpass", lambda prompt="": seen.setdefault("out", capsys.readouterr().out) and LINK
    )
    xbox_probe.main(["--redirect-uri", XBOX_REDIRECT])
    assert "https://login.live.com/oauth20_authorize.srf?" in seen["out"]
    assert "Xboxlive.signin+Xboxlive.offline_access" in seen["out"] and f"state={STATE}" in seen["out"]
    assert SECRET not in seen["out"]


def test_a_360_title_uses_the_legacy_achievement_endpoint(fake, capsys):
    assert xbox_probe.main(["--title", FABLE]) == 0
    out = capsys.readouterr().out
    assert "1 in total, 1 earned, Xbox 360 endpoint" in out and "Xbox 360 lists have no icon URL" in out
    kind, request = fake.achievement_requests[-1]
    assert kind == "legacy" and request["headers"]["x-xbl-contract-version"] == xbox_probe.xbox.LEGACY_CONTRACT


def test_missing_rarity_is_a_warning(fake, capsys):
    fake.achievements[HALO] = [xbox_one_achievement(1, "On My Mark")]
    assert xbox_probe.main([]) == 0
    assert "WARN  rarity missing" in capsys.readouterr().out


def test_missing_app_settings_fail_before_any_request(fake, capsys, settings_env):
    settings_env(xbox_client_id="", xbox_client_secret="")
    assert xbox_probe.main([]) == 1
    assert "XBOX_CLIENT_ID" in capsys.readouterr().out
    assert fake.calls == []


@pytest.mark.parametrize(
    "code, text",
    [(2148916233, "no Xbox profile"), (2148916238, "child account")],
)
def test_xsts_errors_are_explained(fake, capsys, code, text):
    fake.xsts_error = code
    assert xbox_probe.main([]) == 1
    assert text in capsys.readouterr().out


def test_a_pasted_address_for_another_login_is_refused(fake, capsys, monkeypatch):
    monkeypatch.setattr(xbox_probe.getpass, "getpass", lambda prompt="": f"{XBOX_REDIRECT}?code=c&state=other")
    assert xbox_probe.main([]) == 1
    assert "does not belong to this login" in capsys.readouterr().out
    assert not any("oauth20_token" in url for _, url, _ in fake.calls)


def test_a_microsoft_error_in_the_address_is_reported(fake, capsys, monkeypatch):
    monkeypatch.setattr(xbox_probe.getpass, "getpass", lambda prompt="": f"{XBOX_REDIRECT}?error=access_denied")
    assert xbox_probe.main([]) == 1
    assert "access_denied" in capsys.readouterr().out


def test_a_rejected_code_is_reported(fake, capsys):
    fake.token_error = (400, "invalid_grant")
    assert xbox_probe.main([]) == 1
    out = capsys.readouterr().out
    assert "FAIL  exchange the code for tokens" in out and XBOX_CODE not in out


def test_no_title_with_achievements_is_reported(fake, capsys):
    fake.titles = [xbox_title("55", "Netflix", kind="App")]
    assert xbox_probe.main([]) == 1
    assert "no title with achievements" in capsys.readouterr().out
