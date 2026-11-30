import pytest

from app import xbox
from app.util import pkce_challenge
from tests.fakes import XUID, FakeXbox, xbox_legacy_achievement, xbox_one_achievement, xbox_title

SESSION = xbox.XboxSession(XUID, "Chief", "uhs-1", "token-1")


@pytest.fixture(autouse=True)
def azure_app(settings_env):
    settings_env(xbox_client_id="azure-id", xbox_client_secret="azure-secret-zzzz")


@pytest.fixture
def fake(monkeypatch):
    return FakeXbox(monkeypatch)


def test_the_login_url_asks_for_the_xbox_scopes_and_the_token_request_sends_the_secret(fake):
    url = xbox.login_url("http://localhost:8000/api/auth/xbox/callback", "st", "verifier-1")
    assert url.startswith("https://login.live.com/oauth20_authorize.srf?client_id=azure-id&response_type=code")
    assert "scope=Xboxlive.signin+Xboxlive.offline_access" in url and "azure-secret" not in url
    payload = xbox.exchange_code("c", "http://localhost:8000/api/auth/xbox/callback", "verifier-1")
    sent = fake.calls[-1][2]["data"]
    assert sent["client_secret"] == "azure-secret-zzzz" and sent["grant_type"] == "authorization_code"
    assert payload["refresh_token"] == "refresh-1" and payload["access_expires_at"]
    assert "code_challenge_method=S256" in url and f"code_challenge={pkce_challenge('verifier-1')}" in url
    assert sent["code_verifier"] == "verifier-1"


def test_only_a_rejected_refresh_token_is_an_auth_error(fake):
    fake.token_error = (400, "invalid_grant")
    with pytest.raises(xbox.XboxAuthError):
        xbox.refresh_tokens("old")
    fake.token_error = (400, "invalid_request")
    with pytest.raises(xbox.XboxError) as caught:
        xbox.refresh_tokens("old")
    assert not isinstance(caught.value, xbox.XboxAuthError)
    fake.token_error = (503, "down")
    with pytest.raises(xbox.XboxError):
        xbox.refresh_tokens("old")


def test_the_xsts_answer_gives_the_identity_and_the_header(fake):
    session = xbox.xbox_session("access")
    assert (session.xuid, session.gamertag) == (XUID, fake.gamertag)
    assert session.authorization == "XBL3.0 x=9876543210987654321;xsts-token-bbbb"
    assert fake.calls[0][2]["json"]["Properties"]["RpsTicket"] == "d=access"


def test_an_unknown_xsts_error_has_a_generic_message(fake):
    fake.xsts_error = 2148916999
    with pytest.raises(xbox.XboxError, match="refused this Microsoft account"):
        xbox.xbox_session("access")


@pytest.mark.parametrize(
    ("code", "reason"),
    [(2148916235, "xbox_no_region"), (2148916236, "xbox_adult_verification"), (2148916237, "xbox_adult_verification")],
)
def test_country_and_age_refusals_have_their_own_reason_and_no_retry_advice(fake, code, reason):
    fake.xsts_error = code
    with pytest.raises(xbox.XboxError) as caught:
        xbox.xbox_session("access")
    assert caught.value.reason == reason and "try again" not in str(caught.value)


def test_achievements_follow_the_paging_and_read_both_shapes(fake):
    fake.achievements = {
        "1": [
            xbox_one_achievement(i, f"A{i}", earned_at="2026-01-02T03:04:05.1234567Z" if i == 0 else None)
            for i in range(5)
        ],
        "2": [
            xbox_legacy_achievement(3, "Old", earned_at="2012-05-06T07:08:09.0000000Z"),
            xbox_legacy_achievement(4, "Old2"),
        ],
    }
    fake.page_size = 2
    items = xbox.fetch_achievements(SESSION, "1", legacy=False)
    assert len(items) == 5 and len(fake.achievement_requests) == 3
    first = items[0]
    assert first["earned"] and first["earned_at"].year == 2026 and first["description"] == "A0 done"
    assert first["icon_url"].endswith("id=0") and not items[1]["earned"] and items[1]["earned_at"] is None
    assert items[1]["description"] == "Do A1"
    old = xbox.fetch_achievements(SESSION, "2", legacy=True)
    assert [(i["achievement_id"], i["earned"]) for i in old] == [(3, True), (4, False)]
    assert old[0]["icon_url"] is None and old[0]["earned_at"].year == 2012
    assert fake.achievement_requests[-1][1]["headers"]["x-xbl-contract-version"] == xbox.LEGACY_CONTRACT


def test_a_rate_limit_is_its_own_error(fake):
    fake.failing["userstats"] = 429
    with pytest.raises(xbox.XboxRateLimited):
        xbox.fetch_minutes_played(SESSION, "scid-1")


def test_a_title_without_a_playtime_stat_has_none(fake):
    assert xbox.fetch_minutes_played(SESSION, "scid-1") is None
    fake.minutes["scid-1"] = 90
    assert xbox.fetch_minutes_played(SESSION, "scid-1") == 90


def test_only_titles_for_the_360_alone_use_the_legacy_endpoint():
    assert xbox.is_legacy(xbox_title("1", "A", devices=("Xbox360",)))
    assert not xbox.is_legacy(xbox_title("1", "A", devices=("Xbox360", "XboxOne")))
    assert not xbox.is_legacy(xbox_title("1", "A", devices=()))


def test_the_achievement_source_version_decides_before_the_devices():
    assert xbox.is_legacy(xbox_title("1", "A", devices=("XboxOne",), source_version=1))
    assert not xbox.is_legacy(xbox_title("1", "A", devices=("Xbox360",), source_version=2))


def test_a_refresh_answer_without_a_refresh_token_keeps_the_stored_one(fake, monkeypatch):
    monkeypatch.setattr(xbox, "_token_request", lambda data: {"access_token": "a", "expires_in": 3600})
    assert xbox.refresh_tokens("stored")["refresh_token"] == "stored"


def test_a_cut_title_history_is_logged(fake, caplog, monkeypatch):
    monkeypatch.setattr(xbox, "HISTORY_LIMIT", 1)
    fake.titles = [xbox_title("1", "A")]
    assert len(xbox.fetch_title_history(SESSION)) == 1
    assert "cut at 1 titles" in caplog.text
