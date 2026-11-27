"""Per-game targets (beat / complete) and the "gone cold" list of GET /completion."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app import progress
from app.models import BoardCard, BoardColumn, IGDBGame, SteamLibraryItem
from tests.helpers import new_profile, record
from tests.test_completion import on_board, steam_list, utc

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


def set_target(client, headers, card_id, target):
    return client.patch(f"/api/v1/cards/{card_id}", json={"target": target}, headers=headers)


def card_id(factory, igdb_id):
    with factory() as db:
        return db.scalar(select(BoardCard.id).where(BoardCard.igdb_id == igdb_id))


def test_target_is_validated_saved_and_cleared(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    cid = card_id(factory, 1)
    assert set_target(client, headers, cid, "beat").json()["target"] == "beat"
    assert set_target(client, headers, cid, "platinum").status_code == 422
    assert set_target(client, headers, cid, "").status_code == 422
    # other fields leave it alone
    assert client.patch(f"/api/v1/cards/{cid}", json={"notes": "hi"}, headers=headers).json()["target"] == "beat"
    board = client.get("/api/v1/board", headers=headers).json()
    assert next(c for col in board["columns"] for c in col["cards"])["target"] == "beat"
    assert client.get("/api/v1/games/1", headers=headers).json()["card"]["target"] == "beat"
    assert set_target(client, headers, cid, "complete").json()["target"] == "complete"
    assert set_target(client, headers, cid, None).json()["target"] is None


def test_target_survives_removing_and_adding_the_game_again(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    cid = card_id(factory, 1)
    set_target(client, headers, cid, "complete")
    assert client.delete(f"/api/v1/cards/{cid}", headers=headers).status_code == 204
    added = client.post("/api/v1/games", json={"igdb_id": 1}, headers=headers)
    assert added.status_code in (200, 201), added.text
    assert client.get("/api/v1/games/1", headers=headers).json()["card"]["target"] == "complete"


def test_target_is_in_the_export(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    on_board(factory, pid, 2)
    set_target(client, headers, card_id(factory, 1), "beat")
    games = client.get("/api/v1/export.json", headers=headers).json()["games"]
    assert {g["igdb_id"]: g["target"] for g in games} == {1: "beat", 2: None}


def test_beat_target_progress_is_capped_until_the_game_is_finished(client, factory):
    pid, headers = new_profile(client)
    for i in (1, 2, 3, 4):
        on_board(factory, pid, i, f"G{i}", target="beat")
    with factory() as db:
        for i in (1, 2, 3):
            db.get(IGDBGame, i).ttb_normally = 10 * 3600  # game 4: unknown
        db.add(SteamLibraryItem(profile_id=pid, app_id="1", source_title="a", igdb_id=1, playtime_forever=300))
        db.add(SteamLibraryItem(profile_id=pid, app_id="2", source_title="b", igdb_id=2, playtime_forever=1500))
        db.add(SteamLibraryItem(profile_id=pid, app_id="3", source_title="c", igdb_id=3, playtime_forever=1500))
        db.get(BoardCard, card_id(factory, 3)).finish_date = utc(2026, 1, 1).date()
        db.commit()
    rows = client.get("/api/v1/completion", headers=headers).json()["targets"]
    got = [(r["igdb_id"], r["met"], r["progress"]) for r in rows]
    # unmet first by progress (capped at 99, unknown last), then the met one
    assert got == [(2, False, 99), (1, False, 50), (4, False, None), (3, True, 100)]
    assert rows[0] == {
        "igdb_id": 2, "game_name": "G2", "cover_url": "//c/2.jpg", "target": "beat", "met": False, "progress": 99,
    }  # fmt: skip


def test_complete_target_is_met_by_platinum_or_mastered_and_shows_the_best_list(client, factory):
    pid, headers = new_profile(client)
    for i in (1, 2, 3):
        on_board(factory, pid, i, f"G{i}", target="complete")
    done = utc(2026, 1, 1)
    steam_list(factory, pid, 1, "11", [("a", done, 1.0, False), ("b", None, 1.0, False), ("c", None, 1.0, False)])
    steam_list(factory, pid, 2, "12", [("a", done, 1.0, False)])  # mastered
    rows = client.get("/api/v1/completion", headers=headers).json()["targets"]
    assert [(r["igdb_id"], r["met"], r["progress"]) for r in rows] == [(1, False, 33), (3, False, None), (2, True, 100)]


def test_games_without_a_target_and_other_profiles_are_left_out(client, factory):
    pid, headers = new_profile(client, "Alice")
    other, bob = new_profile(client, "Bob")
    on_board(factory, pid, 1, target="beat")
    on_board(factory, pid, 2)
    assert [r["igdb_id"] for r in client.get("/api/v1/completion", headers=headers).json()["targets"]] == [1]
    body = client.get("/api/v1/completion", headers=bob).json()
    assert body["targets"] == [] and body["gone_cold"] == []


def _played(factory, pid, igdb_id, minutes, days_ago, *, last_played=None):
    """A Steam item at `minutes`, with a baseline then an increase `days_ago` before NOW."""
    app = str(igdb_id)
    with factory() as db:
        db.add(
            SteamLibraryItem(
                profile_id=pid, app_id=app, source_title=app, igdb_id=igdb_id, playtime_forever=minutes,
                last_played_at=last_played,
            )
        )  # fmt: skip
        db.commit()
    record(factory, pid, [(app, igdb_id, 0)], NOW - timedelta(days=days_ago + 400))
    record(factory, pid, [(app, igdb_id, minutes)], NOW - timedelta(days=days_ago, hours=1))


def cold(factory, pid):
    with factory() as db:
        return progress.gone_cold(db, pid, NOW)


def test_gone_cold_window_edges(client, factory):
    pid, _ = new_profile(client)
    for igdb_id, days in ((1, 29), (2, 30), (3, 365), (4, 366)):
        on_board(factory, pid, igdb_id, f"G{igdb_id}")
        _played(factory, pid, igdb_id, 120, days)
    rows = cold(factory, pid)
    assert {r["igdb_id"]: r["days_ago"] for r in rows} == {2: 30, 3: 365}


def test_gone_cold_needs_an_hour_and_no_finish_date(client, factory):
    pid, _ = new_profile(client)
    for igdb_id, minutes in ((1, 59), (2, 60)):
        on_board(factory, pid, igdb_id, f"G{igdb_id}")
        _played(factory, pid, igdb_id, minutes, 40)
    on_board(factory, pid, 3, "Finished", finish_date=utc(2026, 1, 1).date())
    _played(factory, pid, 3, 600, 40)
    assert [r["igdb_id"] for r in cold(factory, pid)] == [2]


def test_gone_cold_prefers_the_newer_of_snapshot_and_store_last_played(client, factory):
    pid, _ = new_profile(client)
    on_board(factory, pid, 1, "Recent")
    _played(factory, pid, 1, 120, 100, last_played=NOW - timedelta(days=5))  # played lately per the store
    on_board(factory, pid, 2, "Stale")
    _played(factory, pid, 2, 120, 10, last_played=NOW - timedelta(days=90))  # a sync saw it 10 days ago
    on_board(factory, pid, 3, "StoreOnly")  # no snapshots, only the store date
    with factory() as db:
        db.add(SteamLibraryItem(profile_id=pid, app_id="s3", source_title="s", igdb_id=3, playtime_forever=300,
                                last_played_at=NOW - timedelta(days=50)))  # fmt: skip
        db.commit()
    on_board(factory, pid, 4, "Never")  # played, but nothing says when
    with factory() as db:
        db.add(SteamLibraryItem(profile_id=pid, app_id="s4", source_title="s", igdb_id=4, playtime_forever=300))
        db.commit()
    assert [(r["igdb_id"], r["days_ago"]) for r in cold(factory, pid)] == [(3, 50)]


def test_gone_cold_is_sorted_by_hours_limited_to_ten_and_shaped(client, factory):
    pid, headers = new_profile(client)
    for igdb_id in range(1, 13):
        on_board(factory, pid, igdb_id, f"G{igdb_id}")
        _played(factory, pid, igdb_id, 60 + igdb_id * 30, 45)
    rows = cold(factory, pid)
    assert [r["igdb_id"] for r in rows] == list(range(12, 2, -1))
    assert rows[-1] == {
        "igdb_id": 3, "game_name": "G3", "cover_url": "//c/3.jpg", "played_hours": 2.5,
        "last_played": "2026-10-10T14:00:00+00:00", "days_ago": 45,
    }  # fmt: skip
    # served by the API as well (real clock: these are far in the past)
    assert "gone_cold" in client.get("/api/v1/completion", headers=headers).json()


def test_endless_is_accepted_and_clears_like_the_others(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    cid = card_id(factory, 1)
    assert set_target(client, headers, cid, "endless").json()["target"] == "endless"
    assert client.get("/api/v1/games/1", headers=headers).json()["card"]["target"] == "endless"
    assert set_target(client, headers, cid, "Endless").status_code == 422
    assert set_target(client, headers, cid, None).json()["target"] is None


def test_endless_games_are_out_of_every_backlog_figure_but_keep_achievements(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, "Plain", created_at=utc(2026, 1, 5))
    on_board(factory, pid, 2, "Dota", created_at=utc(2026, 1, 5), target="endless")
    on_board(factory, pid, 3, "Sandbox", created_at=utc(2026, 1, 5), target="endless")
    with factory() as db:
        for i in (1, 2):
            db.get(IGDBGame, i).ttb_normally = 10 * 3600
        db.commit()
    # game 3 is half done on Steam: still almost there; game 2 is played past its main time
    steam_list(factory, pid, 3, "13", [("a", utc(2026, 1, 1), 1.0, False), ("b", None, 1.0, False)])
    _played(factory, pid, 2, 900, 40)
    _played(factory, pid, 1, 300, 40)  # a non-endless game does show up
    body = client.get("/api/v1/completion", headers=headers).json()
    assert [r["igdb_id"] for r in body["quick_wins"]] == [1]
    assert body["maybe_finished"] == []
    assert body["targets"] == []
    assert body["pace"]["backlog"] == 1
    assert [r["igdb_id"] for r in body["almost_there"]] == [3]
    with factory() as db:
        assert [r["igdb_id"] for r in progress.gone_cold(db, pid, NOW)] == [1]
        assert progress.burndown(db, pid, today=date(2026, 3, 1))[-1]["backlog"] == 1
    with factory() as db:  # the first status is the Wishlist, which Stats leaves out anyway
        owned = db.scalar(select(BoardColumn.id).where(BoardColumn.profile_id == pid, BoardColumn.name == "Owned"))
        for card in db.scalars(select(BoardCard).where(BoardCard.profile_id == pid)):
            card.column_id = owned
        db.commit()
    assert client.get("/api/v1/stats", headers=headers).json()["backlog"] == {"hours": 10.0, "games": 1, "unknown": 0}
    # judged by the current target, with no history: back to "beat" and it returns everywhere
    set_target(client, headers, card_id(factory, 2), "beat")
    body = client.get("/api/v1/completion", headers=headers).json()
    assert body["pace"]["backlog"] == 2
    assert [r["igdb_id"] for r in body["maybe_finished"]] == [2]
    assert [r["igdb_id"] for r in body["targets"]] == [2]
    with factory() as db:
        assert progress.burndown(db, pid, today=date(2026, 3, 1))[-1]["backlog"] == 2


def test_endless_games_keep_their_trophies_goals_and_counts(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, "Dota", target="endless")
    steam_list(factory, pid, 1, "11", [("a", utc(2026, 1, 1), 1.0, False)])  # mastered
    body = client.get("/api/v1/completion", headers=headers).json()
    assert [r["igdb_id"] for r in body["trophy_case"]] == [1]
    assert body["totals"]["mastered"] == 1
    assert body["targets"] == []
