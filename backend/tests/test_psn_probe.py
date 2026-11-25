import httpx
from fakehttp import Router

from app import psn_probe
from app.probe_common import Checklist, Redactor

TOKEN = "access-token-aaaa1111"


def title(np_id, platform, defined=3):
    return {"npCommunicationId": np_id, "trophyTitleName": np_id, "trophyTitlePlatform": platform,
            "definedTrophies": {"bronze": defined, "silver": 0, "gold": 0, "platinum": 0}}  # fmt: skip


def trophies(n, hidden_bare=False):
    out = []
    for i in range(n):
        t = {"trophyId": i, "trophyType": "bronze", "trophyHidden": i == 0, "trophyName": f"n{i}", "trophyDetail": "d", "trophyIconUrl": "https://i.playstation.net/x.png", "trophyEarnedRate": "1.5"}  # fmt: skip
        if hidden_bare and i == 0:
            t["trophyName"] = t["trophyDetail"] = ""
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


def test_paging_hidden_and_rate_location(monkeypatch, capsys):
    def behaviour(s):
        return {
            "totalItemCount": 500,
            "trophies": [
                {k: v for k, v in t.items() if k != "trophyEarnedRate"} for t in trophies(3, hidden_bare=True)
            ],
        }

    make_router(monkeypatch, behaviour)
    report = Checklist("PlayStation probe", Redactor())
    psn_probe.check_trophy_details(report, TOKEN, [title("NPWR1", "PS4")])
    out = capsys.readouterr().out
    assert "paging params may be needed" in out
    assert "empty: trophyDetail, trophyName" in out
    assert "trophyEarnedRate, PS4: in neither" in out


def test_no_lists(capsys):
    report = Checklist("PlayStation probe", Redactor())
    psn_probe.check_trophy_details(report, TOKEN, [title("NPWR9", "PS3")])
    assert "no PS4/PS5 trophy list" in capsys.readouterr().out and report.counts["FAIL"] == 0


def test_the_online_id_is_never_printed(monkeypatch, capsys):
    from app import psn

    monkeypatch.setenv("PSN_NPSSO", "a" * 64)
    monkeypatch.setattr(psn, "_exchange_npsso", lambda npsso: {"access_token": "tok", "refresh_token": "ref"})
    monkeypatch.setattr(psn, "_fetch_online_id", lambda token: "SecretOnlineId")
    monkeypatch.setattr(psn, "_token_request", lambda data: {"expires_in": 600})

    def stop(*a, **k):
        raise psn.PSNError("stop here")

    monkeypatch.setattr(psn, "fetch_played", stop)
    psn_probe.main([])
    out = capsys.readouterr().out
    assert "read the online id" in out and "SecretOnlineId" not in out
