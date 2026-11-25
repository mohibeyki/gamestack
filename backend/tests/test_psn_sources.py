# ruff: noqa: F811  (pytest fixtures shared from test_psn are re-declared as test arguments)
"""PlayStation sync phases 2-5: purchased games, trophies, better matching, suggestions, reconnect, backoff."""

import json
import sqlite3
import subprocess
import sys

from sqlalchemy import select

from app import matching, psn
from app.models import BoardCard, BoardColumn, PSNLibraryItem
from tests.test_psn import (  # noqa: F401  (fixtures)
    BACKEND,
    client,
    connect,
    factory,
    fake,
    fake_igdb,
    new_profile,
    no_background,
    run_sync,
    title,
)


def bought(tid, name, concept, platform="PS5", membership="NONE", product=None):
    return {
        "titleId": tid,
        "conceptId": str(concept) if concept else None,
        "name": name,
        "platform": platform,
        "membership": membership,
        "productId": product or f"UP0000-{tid}_00-PRODUCT",
        "image": {"url": f"https://image.api.playstation.com/{tid}.png"},
        "isActive": True,
    }


def trophy(np_id, name, platform="PS4", progress=0, platinum=0, last="2024-05-01T00:00:00Z"):
    return {
        "npCommunicationId": np_id,
        "trophyTitleName": name,
        "trophyTitlePlatform": platform,
        "trophyTitleIconUrl": f"https://image.api.playstation.com/trophy/{np_id}.png",
        "progress": progress,
        "earnedTrophies": {"platinum": platinum, "gold": 1, "silver": 2, "bronze": 3},
        "lastUpdatedDateTime": last,
    }


def row(factory, pid, key):
    with factory() as db:
        return db.get(PSNLibraryItem, (pid, key))


def test_purchased_games_merge_with_played_and_flag_ps_plus(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.titles = [title("PPSA1", "Played And Bought", "ps5_native_game", "PT5H", concept=1)]
    fake.purchased = [
        bought("PPSA1", "Played And Bought", 1),
        bought("CUSA2", "Monthly Freebie", 2, platform="PS4", membership="PS_PLUS"),
        bought("CUSA3", "Bought Twice", 3, membership="PS_PLUS"),
        bought("PPSA3", "Bought Twice", 3, membership="NONE"),
    ]
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["purchased_items"] == 4 and summary["played_items"] == 1 and summary["psn_items"] == 3
    both = row(factory, pid, "concept:1")
    assert both.sources == "purchased,played" and both.playtime_forever == 300 and not both.ps_plus
    freebie = row(factory, pid, "concept:2")
    assert freebie.sources == "purchased" and freebie.ps_plus and freebie.platforms == "PS4"
    assert freebie.image_url == "https://image.api.playstation.com/CUSA2.png"
    assert freebie.raw_data["product_ids"] == ["UP0000-CUSA2_00-PRODUCT"]
    assert not row(factory, pid, "concept:3").ps_plus  # bought outright as well


def test_a_failed_purchased_list_is_reported_and_keeps_what_only_it_knew(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.purchased = [bought("CUSA2", "Freebie", 2, membership="PS_PLUS")]
    fake.titles = [title("PPSA1", "Played", "ps5_native_game", "PT1H", concept=1)]
    assert run_sync(client, factory, h)[0] == "completed"
    fake.purchased_status = 500
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed"
    assert [s["source"] for s in summary["skipped_sources"]] == ["purchased"]
    kept = row(factory, pid, "concept:2")
    assert kept is not None and kept.ps_plus and kept.sources == "purchased"
    assert summary["removed"] == 0


def test_every_list_failing_fails_the_run(client, factory, fake, monkeypatch):
    _, h = new_profile(client)
    connect(client, h)
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    fake.total = 9  # played: partial
    fake.purchased_status = 404
    fake.trophy_status = 404
    status, _, error = run_sync(client, factory, h)
    assert status == "failed" and "partial library" in error


def test_trophies_link_by_title_id_then_by_name_and_old_consoles_become_items(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.titles = [
        title("CUSA1", "Linked Game", "ps4_game", "PT2H", concept=1),
        title("CUSA2", "Named Game™", "ps4_game", "PT2H", concept=2),
    ]
    fake.links = {"CUSA1": ["NPWR1_00"]}
    fake.trophies = [
        trophy("NPWR1_00", "A Different Trophy Name", progress=40),
        trophy("NPWR2_00", "Named Game", progress=100, platinum=1, last="2024-06-01T00:00:00Z"),
        trophy("NPWR3_00", "Old Vita Game", platform="PSVITA", progress=10),
    ]
    status, summary, error = run_sync(client, factory, h)
    assert status == "completed", error
    assert summary["trophy_titles"] == 3 and summary["linked_trophies"] == 2 and summary["psn_items"] == 3
    linked = row(factory, pid, "concept:1")
    assert linked.trophy_progress == 40 and not linked.platinum and linked.sources == "played,trophies"
    named = row(factory, pid, "concept:2")
    assert named.platinum and named.trophy_progress == 100 and named.last_trophy_at.month == 6
    vita = row(factory, pid, "trophy:NPWR3_00")
    assert vita.platforms == "Vita" and vita.sources == "trophies" and vita.playtime_forever is None
    # Links are cached on the rows: a second sync does not ask Sony again.
    link_calls = len([c for c in fake.calls if c[1].endswith("/titles/trophyTitles")])
    assert link_calls == 1
    run_sync(client, factory, h)
    assert len([c for c in fake.calls if c[1].endswith("/titles/trophyTitles")]) == link_calls


def test_a_platinum_puts_a_new_card_in_completed_but_never_moves_an_existing_one(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {"Plat Game": 700})
    fake.titles = [title("CUSA1", "Plat Game", "ps4_game", "PT20H", concept=1)]
    fake.trophies = [trophy("NPWR1_00", "Plat Game", progress=100, platinum=1)]
    assert run_sync(client, factory, h)[0] == "completed"
    with factory() as db:
        card = db.scalar(select(BoardCard).where(BoardCard.profile_id == pid, BoardCard.igdb_id == 700))
        assert db.get(BoardColumn, card.column_id).name == "Completed"
    stores = client.get("/api/v1/games/700", headers=h).json()["stores"]
    assert stores[0]["platinum"] is True and stores[0]["trophy_progress"] == 100


def test_playstation_store_ids_match_before_titles(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    searches = []
    fake_igdb(monkeypatch, {}, store={"UP0000-CUSA9_00-PRODUCT": 901}, searches=searches)
    fake.purchased = [bought("CUSA9", "Some Odd Store Name", 9, platform="PS4")]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["matched_by_store_id"] == 1
    assert row(factory, pid, "concept:9").match_method == "store_id" and searches == []


def test_platform_search_uses_alternative_names_and_edition_suffixes(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    searches = []
    fake_igdb(monkeypatch, {"Biohazard Village": 11, "Days Gone": 12}, alt={"Biohazard Village": ["Resident Evil Village"]},
              searches=searches)  # fmt: skip
    fake.titles = [
        title("PPSA1", "Resident Evil Village", "ps5_native_game", "PT1H", concept=1),
        title("CUSA2", "Days Gone Digital Deluxe Edition", "ps4_game", "PT1H", concept=2),
    ]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["matched_by_platform_search"] == 2
    assert row(factory, pid, "concept:1").igdb_id == 11 and row(factory, pid, "concept:2").igdb_id == 12
    assert ("Resident Evil Village", [167]) in searches
    assert ("Days Gone", [48]) in searches


def test_ambiguous_titles_stay_unmatched_and_suggestions_rank_exact_first(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    _, other = new_profile(client, "Bob")
    connect(client, h)
    fake_igdb(monkeypatch, {"Doom": 1, "Doom ": 2})  # two games normalise to the same name
    fake.titles = [title("CUSA1", "Doom", "ps4_game", "PT1H", concept=1)]
    status, summary, _ = run_sync(client, factory, h)
    assert summary["unmatched"] == 1
    monkeypatch.setattr(
        matching,
        "search_games",
        lambda db, pid, t, limit=10, **kw: [
            {"id": 5, "name": "Doom Eternal", "cover": {"url": "//images.igdb.com/x/t_thumb/a.jpg"}},
            {"id": 1, "name": "DOOM", "first_release_date": 1463097600},
        ],
    )
    url = "/api/v1/sync/psn/items/concept%3A1/candidates"
    assert client.get(url, headers=other).status_code == 404
    candidates = client.get(url, headers=h).json()["candidates"]
    assert [c["igdb_id"] for c in candidates] == [1, 5]
    assert candidates[0]["release_date"] == "2016-05-13"
    assert candidates[1]["cover_url"] == "https://images.igdb.com/x/t_thumb/a.jpg"


def test_a_rejected_refresh_asks_to_reconnect_and_stops_auto_sync(client, factory, fake):
    pid, h = new_profile(client)
    connect(client, h)
    with factory() as db:
        from app.integrations import credentials_for, save_credentials

        creds = credentials_for(db, pid, "psn")
        save_credentials(db, pid, "psn", {**creds, "access_expires_at": "2000-01-01T00:00:00+00:00"})
    fake.refresh_status = 400
    status, _, error = run_sync(client, factory, h)
    assert status == "failed" and error == psn.EXPIRED
    state = client.get("/api/v1/integrations", headers=h).json()["psn"]
    assert state["needs_reconnect"] is True and state["configured"] is False
    assert client.post("/api/v1/sync/psn", headers=h).status_code == 409
    fake.refresh_status = 200
    connect(client, h)  # a fresh NPSSO clears it
    state = client.get("/api/v1/integrations", headers=h).json()["psn"]
    assert state["needs_reconnect"] is False and state["configured"] is True


def test_rate_limits_are_retried_with_backoff(client, factory, fake, monkeypatch):
    _, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    waits = []
    monkeypatch.setattr(psn, "_sleep", waits.append)
    fake.statuses = [429, 503]
    fake.titles = [title("CUSA1", "Game", "ps4_game", "PT1H")]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["played_items"] == 1 and waits == [1.0, 1.0]


def test_playstation_images_are_allowed_by_the_content_security_policy(client):
    csp = client.get("/api/v1/health").headers["content-security-policy"]
    assert "https://image.api.playstation.com" in csp


def test_migration_0006_marks_existing_items_as_played(tmp_path):
    db_file = tmp_path / "up.db"
    env = {"DATABASE_URL": f"sqlite:///{db_file}", "PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND)}

    def alembic(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, check=True, capture_output=True)

    alembic("upgrade", "0005_psn_library")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO profiles (id,name,name_key,created_at) VALUES (1,'Me','me','2026-01-01')")
        con.execute(
            "INSERT INTO psn_library_items (profile_id,title_id,source_title,platforms,app_type,raw_data,"
            "first_seen_at,last_seen_at,updated_at) VALUES (1,'concept:1','X','PS5','game','{}',"
            "'2026-01-01','2026-01-01','2026-01-01')"
        )
    alembic("upgrade", "head")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT sources, ps_plus, platinum FROM psn_library_items").fetchone() == ("played", 0, 0)
    alembic("downgrade", "0005_psn_library")


def test_the_probe_reports_each_step_and_saves_scrubbed_samples(fake, monkeypatch, capsys, tmp_path):
    from app import psn_probe

    monkeypatch.setenv("PSN_NPSSO", "b" * 64)
    fake.titles = [title("CUSA1", "Probe Game", "ps4_game", "PT3H", concept=1)]
    fake.purchased = [bought("CUSA1", "Probe Game", 1)]
    fake.trophies = [{**trophy("NPWR1_00", "Probe Game", progress=50), "accountId": "123"}]
    fake.links = {"CUSA1": ["NPWR1_00"]}
    monkeypatch.setattr(psn, "_request", psn._request)  # --verbose wraps it; restore it for later tests
    assert psn_probe.main(["--save", str(tmp_path), "--verbose"]) == 0
    out = capsys.readouterr().out
    assert "All steps passed." in out and "1 games after merging; 1 trophy lists attached" in out
    assert "access-" not in out and "refresh-" not in out and "b" * 64 not in out
    saved = (tmp_path / "trophies.json").read_text()
    assert '"<removed>"' in saved and "123" not in saved
    fake.purchased_status = 500
    monkeypatch.setattr(psn, "_sleep", lambda s: None)
    assert psn_probe.main([]) == 1
    assert "FAIL  purchased games" in capsys.readouterr().out


def test_purchased_request_matches_the_web_library(client, factory, fake, monkeypatch):
    """Sony rejects larger pages with HTTP 400; ask exactly like library.playstation.com does."""
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.purchased = [bought(f"PPSA{i}", f"Game {i}", 100 + i) for i in range(30)]
    run_sync(client, factory, h)
    calls = [kw for method, url, kw in fake.calls if url.endswith("/graphql/v1/op")]
    sizes = [json.loads(kw["params"]["variables"])["size"] for kw in calls]
    assert sizes == [24, 24]  # 30 games: one full page, then a short one
    assert all(kw["headers"]["Content-Type"] == "application/json" for kw in calls)
    with factory() as db:
        assert len(db.scalars(select(PSNLibraryItem).where(PSNLibraryItem.profile_id == pid)).all()) == 30


def test_played_service_gives_ownership_and_ps_plus_when_purchased_list_fails(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {})
    fake.purchased_status = 400
    fake.titles = [
        {**title("PPSA1", "Bought Game", "ps5_native_game", "PT5H", concept=1), "service": "none(purchased)"},
        {**title("PPSA2", "Plus Game", "ps5_native_game", "PT2H", concept=2), "service": "ps_plus"},
        {**title("PPSA3", "Free Game", "ps5_native_game", "PT1H", concept=3), "service": "other"},
    ]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed"
    assert [s["source"] for s in summary["skipped_sources"]] == ["purchased"]
    items = {i["title"]: i for i in client.get("/api/v1/sync/psn/items", headers=h).json()["items"]}
    assert (items["Bought Game"]["owned"], items["Bought Game"]["ps_plus"]) == (True, False)
    assert (items["Plus Game"]["owned"], items["Plus Game"]["ps_plus"]) == (False, True)
    assert (items["Free Game"]["owned"], items["Free Game"]["ps_plus"]) == (False, False)


def test_purchases_without_concept_join_their_played_and_same_named_entries():
    played = [
        {
            **title("PPSA10", "Overlap Game", "ps5_native_game", "PT3H", concept=500),
            "concept": {"id": 500, "name": "Overlap Game", "titleIds": ["PPSA10", "CUSA10"]},
        }
    ]
    purchased = [
        bought("CUSA10", "Overlap Game", None, platform="PS4"),  # joined via the concept's title ids
        bought("CUSA20", "Twin Game™", None, platform="PS4"),  # PS4 + PS5 copies of one purchase
        bought("PPSA20", "Twin Game", None, platform="PS5"),
        bought("CUSA30", "Overlap Game", None, platform="PS4"),  # another edition: joins by name
    ]
    merged = psn.merge_titles(played, purchased)
    assert sorted(merged) == ["CUSA20", "concept:500"]
    overlap = merged["concept:500"]
    assert overlap["sources"] == {"played", "purchased"} and overlap["playtime"] == 180
    assert overlap["title_ids"] == {"PPSA10", "CUSA10", "CUSA30"}
    assert merged["CUSA20"]["platforms"] == {"PS4", "PS5"}


def test_non_games_are_stored_as_other_and_never_matched(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    searches: list = []
    fake_igdb(monkeypatch, {"Real Game": 7}, searches=searches)
    fake.purchased = [
        bought("CUSA1", "Spotify", None),
        bought("CUSA2", "FIFA 16 DEMO", None),
        bought("CUSA3", "STAR WARS™ Battlefront™ Beta", None),
        bought("CUSA4", "Real Game", None),
        bought("CUSA5", "Demon's Souls", None),  # "demo" only as a whole word
    ]
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed" and summary["other_items"] == 3
    with factory() as db:
        kinds = {r.source_title: r.app_type for r in db.scalars(select(PSNLibraryItem)).all()}
    assert kinds["Spotify"] == kinds["FIFA 16 DEMO"] == kinds["STAR WARS™ Battlefront™ Beta"] == "other"
    assert kinds["Real Game"] == kinds["Demon's Souls"] == "game"
    unmatched = [i["title"] for i in client.get("/api/v1/sync/psn/unmatched", headers=h).json()["items"]]
    assert unmatched == ["Demon's Souls"]


def test_unplayed_ps_plus_games_stay_out_of_the_library(client, factory, fake, monkeypatch):
    pid, h = new_profile(client)
    connect(client, h)
    fake_igdb(monkeypatch, {"Claimed Only": 1, "Claimed And Played": 2, "Claimed With Trophies": 3})
    fake.purchased = [
        bought("CUSA1", "Claimed Only", None, membership="PS_PLUS"),
        bought("CUSA2", "Claimed And Played", 22, membership="PS_PLUS"),
        bought("CUSA3", "Claimed With Trophies", None, membership="PS_PLUS"),
        bought("CUSA4", "Claimed Unmatched", None, membership="PS_PLUS"),
    ]
    fake.titles = [title("CUSA2", "Claimed And Played", "ps4_game", "PT2H", concept=22)]
    fake.trophies = [trophy("NPWR3_00", "Claimed With Trophies", progress=10)]
    fake.links = {"CUSA3": ["NPWR3_00"]}
    status, summary, _ = run_sync(client, factory, h)
    assert status == "completed"
    assert summary["ps_plus_unplayed"] == 2 and summary["unmatched"] == 0
    with factory() as db:
        cards = {c.igdb_id for c in db.scalars(select(BoardCard).where(BoardCard.profile_id == pid)).all()}
    assert cards == {2, 3}
    assert client.get("/api/v1/sync/psn/unmatched", headers=h).json()["items"] == []
