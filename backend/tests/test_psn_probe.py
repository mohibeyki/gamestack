import httpx
from fakehttp import Router

from app import psn
from probes import psn_probe
from probes.common import Checklist, Redactor
from tests.fakes import bought, trophy
from tests.fakes import title as psn_title

TOKEN = "access-token-aaaa1111"


def title(np_id, platform, defined=3):
    return {"npCommunicationId": np_id, "trophyTitleName": np_id, "trophyTitlePlatform": platform,
            "definedTrophies": {"bronze": defined, "silver": 0, "gold": 0, "platinum": 0}}  # fmt: skip


def trophies(n):
    out = []
    for i in range(n):
        t = {"trophyId": i, "trophyType": "bronze", "trophyHidden": i == 0, "trophyName": f"n{i}", "trophyDetail": "d", "trophyIconUrl": "https://i.playstation.net/x.png", "trophyEarnedRate": "1.5"}  # fmt: skip
        out.append(t)
    return out


def test_picks_one_list_per_kind():
    chosen = psn_probe.pick_trophy_lists([
        title("A", "PS4"), title("B", "PS4"), title("C", "PS5"), title("D", "PS4,PS5"), title("E", "PS3"),
    ])  # fmt: skip
    assert [(k, t["npCommunicationId"]) for k, t in chosen] == [("PS5", "C"), ("PS4", "A"), ("cross-gen PS4+PS5", "D")]


def make_router(monkeypatch, behaviour):
    r = Router(monkeypatch)

    r.on("GET", "/trophies", lambda kw: _answer(kw, behaviour))
    return r


def _answer(kw, behaviour):
    result = behaviour(kw["params"]["npServiceName"])
    if result is None:
        return httpx.Response(400, json={"error": {"message": "bad service"}})
    return result


def test_expected_service_works(monkeypatch, capsys):
    make_router(monkeypatch, lambda s: {"totalItemCount": 3, "trophies": trophies(3)})
    report = Checklist("PlayStation probe", Redactor())
    psn_probe.check_trophy_details(report, TOKEN, [title("NPWR1", "PS5"), title("NPWR2", "PS4")])
    out = capsys.readouterr().out
    assert report.counts["FAIL"] == 0
    assert "app uses npServiceName=trophy2" in out and "works" in out
    assert "one response holds the whole list" in out
    assert TOKEN not in out
    assert "hidden trophies, PS5: 1 hidden; name, detail and icon all present" in out
    assert "in definitions" in out


def test_other_service_name_is_reported_as_failure(monkeypatch, capsys):
    make_router(monkeypatch, lambda s: {"totalItemCount": 3, "trophies": trophies(3)} if s == "trophy" else None)
    report = Checklist("PlayStation probe", Redactor())
    psn_probe.check_trophy_details(report, TOKEN, [title("NPWR1", "PS5")])
    out = capsys.readouterr().out
    assert report.counts["FAIL"] == 1 and "only npServiceName=trophy works" in out


def groups_router(monkeypatch, answer):
    r = Router(monkeypatch)
    r.on("GET", "/trophyGroups", lambda kw: answer(kw["params"]["npServiceName"]))
    return r


def test_trophy_groups_pass_with_the_field_names(monkeypatch, capsys):
    group = {"trophyGroupId": "default", "trophyGroupName": "Base", "trophyGroupIconUrl": "u", "definedTrophies": {}}
    groups_router(monkeypatch, lambda service: {"trophyGroups": [group]})
    report = Checklist("PlayStation probe", Redactor())
    psn_probe.check_trophy_groups(report, TOKEN, [title("NPWR1", "PS5"), title("NPWR2", "PS4")])
    out = capsys.readouterr().out
    assert report.counts["FAIL"] == 0 and report.counts["PASS"] == 4
    assert "trophy groups (definitions), PS5: 1 group(s)" in out
    assert "fields definedTrophies, trophyGroupIconUrl, trophyGroupId, trophyGroupName" in out


def test_trophy_groups_fail_without_a_group_list(monkeypatch, capsys):
    groups_router(monkeypatch, lambda service: httpx.Response(404, json={}))
    report = Checklist("PlayStation probe", Redactor())
    psn_probe.check_trophy_groups(report, TOKEN, [title("NPWR1", "PS5")])
    out = capsys.readouterr().out
    assert report.counts["FAIL"] == 1 and "trophy groups (definitions), PS5: HTTP 404" in out
    assert report.counts["WARN"] == 1  # the user-progress variant is not needed by the sync


def test_the_online_id_is_never_printed(monkeypatch, capsys):
    from app import psn

    monkeypatch.setenv("PSN_NPSSO", "a" * 64)
    monkeypatch.setattr(psn, "_exchange_npsso", lambda npsso: {"access_token": "tok", "refresh_token": "ref"})
    monkeypatch.setattr(
        psn, "_fetch_profile", lambda token: {"online_id": "SecretOnlineId", "account_id": "998877", "avatar_url": None}
    )
    monkeypatch.setattr(psn, "_token_request", lambda data: {"expires_in": 600})

    def stop(*a, **k):
        raise psn.PSNError("stop here")

    monkeypatch.setattr(psn, "fetch_played", stop)
    psn_probe.main([])
    out = capsys.readouterr().out
    assert "PASS  read the profile" in out and "SecretOnlineId" not in out and "998877" not in out
    assert "WARN  profile avatar" in out


def test_the_probe_fails_when_the_account_id_is_missing(monkeypatch, capsys):
    from app import psn

    monkeypatch.setenv("PSN_NPSSO", "a" * 64)
    monkeypatch.setattr(psn, "_exchange_npsso", lambda npsso: {"access_token": "tok", "refresh_token": "ref"})
    monkeypatch.setattr(
        psn, "_fetch_profile", lambda token: {"online_id": "Someone", "account_id": None, "avatar_url": None}
    )
    monkeypatch.setattr(psn, "_token_request", lambda data: {"expires_in": 600})
    monkeypatch.setattr(psn, "fetch_played", lambda *a, **k: (_ for _ in ()).throw(psn.PSNError("stop here")))
    psn_probe.main([])
    out = capsys.readouterr().out
    assert "FAIL  read the profile" in out and "missing account_id" in out and "Someone" not in out


def test_the_probe_reports_each_step_and_saves_scrubbed_samples(fake_psn, monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("PSN_NPSSO", "b" * 64)
    fake_psn.titles = [psn_title("CUSA1", "Probe Game", "ps4_game", "PT3H", concept=1)]
    fake_psn.purchased = [bought("CUSA1", "Probe Game", 1)]
    fake_psn.trophies = [{**trophy("NPWR1_00", "Probe Game", progress=50), "accountId": "123"}]
    fake_psn.links = {"CUSA1": ["NPWR1_00"]}
    monkeypatch.setattr(psn, "_request", psn._request)  # --verbose wraps it; restore it for later tests
    assert psn_probe.main(["--save", str(tmp_path), "--verbose"]) == 0
    out = capsys.readouterr().out
    assert "FAIL  trophy groups" not in out
    assert ", 0 failed." in out and "1 games after merging; 1 trophy lists attached" in out
    assert "access-" not in out and "refresh-" not in out and "b" * 64 not in out
    saved = (tmp_path / "trophies.json").read_text()
    assert '"<removed>"' in saved and "123" not in saved
    fake_psn.purchased_status = 500
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    assert psn_probe.main([]) == 1
    assert "FAIL  purchased games" in capsys.readouterr().out


def test_the_sample_list_marks_apps_instead_of_searching_igdb_for_them(fake_psn, monkeypatch, capsys):
    monkeypatch.setenv("PSN_NPSSO", "b" * 64)
    fake_psn.titles = [
        psn_title("CUSA1", "Probe Game", "ps4_game", "PT3H", concept=1),
        psn_title("CUSA2", "Spotify", "ps4_nongame_mini_app", "PT1H", concept=2),
    ]
    assert psn_probe.main([]) == 0
    out = capsys.readouterr().out
    [spotify] = [line for line in out.splitlines() if "Spotify" in line and line.startswith("  - ")]
    assert spotify.endswith("-> skipped: app or non-game") and "searches IGDB" not in spotify
    assert "-> searches IGDB for" in next(line for line in out.splitlines() if "Probe Game" in line)
