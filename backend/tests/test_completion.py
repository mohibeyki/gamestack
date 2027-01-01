from datetime import date, timedelta

from sqlalchemy import select

from app import progress, upcoming
from app.models import Achievement, BoardCard, BoardColumn, IGDBGame, Profile, PSNLibraryItem, SteamLibraryItem, utcnow
from tests.helpers import add_game, new_profile, trophies, utc


def on_board(factory, pid, igdb_id, name=None, status="Owned", **card):
    add_game(factory, igdb_id, name)
    with factory() as db:
        column = db.scalars(select(BoardColumn).where(BoardColumn.profile_id == pid, BoardColumn.name == status)).one()
        db.add(BoardCard(profile_id=pid, igdb_id=igdb_id, column_id=column.id, position=1024 * igdb_id, **card))
        db.commit()


def steam_list(factory, pid, igdb_id, app, rows):
    with factory() as db:
        db.add(
            SteamLibraryItem(
                profile_id=pid, app_id=app, source_title=f"App {app}", igdb_id=igdb_id, playtime_forever=60
            )
        )
        for ach_id, when, rarity, hidden in rows:
            db.add(Achievement(profile_id=pid, store="steam", item_key=app, game_key=app, achievement_id=ach_id,
                               name=ach_id, hidden=hidden, earned=when is not None, earned_at=when, rarity=rarity))  # fmt: skip
        db.commit()


def psn_list(factory, pid, igdb_id, key, rows):
    with factory() as db:
        db.add(PSNLibraryItem(profile_id=pid, title_id=f"T{key}", source_title=f"Game {key}", igdb_id=igdb_id))
        db.commit()
    trophies(factory, pid, "psn", key, f"T{key}", [r[:4] for r in rows])
    with factory() as db:
        for row in rows:
            if len(row) > 4:
                db.execute(
                    Achievement.__table__.update()
                    .where(
                        Achievement.profile_id == pid, Achievement.game_key == key, Achievement.achievement_id == row[0]
                    )
                    .values(group_id=row[4])
                )
        db.commit()


def completion_of(client, headers, igdb_id):
    stores = client.get(f"/api/v1/games/{igdb_id}/achievements", headers=headers).json()["stores"]
    return [s["completion"] for s in stores]


def test_steam_at_100_percent_is_mastered_and_dated_by_the_last_unlock(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, "Hades")
    steam_list(factory, pid, 1, "10", [("a", utc(2026, 1, 1), 40.0, False), ("b", utc(2026, 2, 1), 0.5, False)])
    assert completion_of(client, headers, 1) == ["mastered"]
    case = client.get("/api/v1/completion", headers=headers).json()
    assert case["trophy_case"] == [
        {"igdb_id": 1, "game_name": "Hades", "cover_url": "https://images.igdb.com/1.jpg", "store": "steam", "game_key": "10",
         "kind": "mastered", "no_achievements": False, "earned_at": "2026-02-01T12:00:00+00:00", "total": 2, "rarest_rarity": 0.5}
    ]  # fmt: skip
    assert case["totals"] == {"platinum": 0, "mastered": 1, "by_year": [{"year": 2026, "count": 1}]}
    board = client.get("/api/v1/board", headers=headers).json()
    card = next(c for col in board["columns"] for c in col["cards"])
    assert card["platinum"] is True and card["achievement_percent"] == 100


def test_playstation_platinum_complete_and_mastered_without_a_platinum(client, factory):
    pid, headers = new_profile(client)
    for i in (1, 2, 3):
        on_board(factory, pid, i)

    psn_list(factory, pid, 1, "NPWR1", [("p", utc(2026, 3, 1), "platinum", 2.0, "default"), ("g", utc(2026, 3, 5), "gold", 30.0, "default"),
                                        ("d", None, "bronze", 5.0, "001")])  # fmt: skip

    psn_list(
        factory,
        pid,
        2,
        "NPWR2",
        [("p", utc(2026, 4, 1), "platinum", 3.0, "default"), ("d", utc(2026, 4, 9), "bronze", 1.0, "001")],
    )

    psn_list(factory, pid, 3, "NPWR3", [("a", utc(2026, 5, 1), "gold", 8.0), ("b", utc(2026, 5, 2), "bronze", 9.0)])
    assert completion_of(client, headers, 1) == ["platinum"]
    assert completion_of(client, headers, 2) == ["complete"]
    assert completion_of(client, headers, 3) == ["mastered"]
    case = client.get("/api/v1/completion", headers=headers).json()
    by_game = {c["igdb_id"]: c for c in case["trophy_case"]}
    assert by_game[1]["kind"] == "platinum" and by_game[1]["earned_at"].startswith("2026-03-01")
    assert by_game[1]["rarest_rarity"] == 2.0
    assert by_game[2]["kind"] == "platinum" and by_game[3]["kind"] == "mastered"
    assert [c["igdb_id"] for c in case["trophy_case"]] == [3, 2, 1]
    assert case["totals"]["platinum"] == 2 and case["totals"]["mastered"] == 1


def test_dismissed_and_off_board_games_do_not_count(client, factory):
    pid, headers = new_profile(client)
    add_game(factory, 1)
    steam_list(factory, pid, 1, "10", [("a", utc(2026, 1, 1), 10.0, False)])
    assert client.get("/api/v1/completion", headers=headers).json()["trophy_case"] == []


def test_almost_there_orders_by_remaining_and_masks_hidden_achievements(client, factory):
    pid, headers = new_profile(client)
    for i in (1, 2, 3, 4):
        on_board(factory, pid, i, f"G{i}")
    done = utc(2026, 1, 1)

    steam_list(
        factory,
        pid,
        1,
        "11",
        [("a", done, 1.0, False), ("b", done, 1.0, False), ("c", done, 1.0, False), ("secret", None, 3.0, True)],
    )
    steam_list(
        factory,
        pid,
        2,
        "12",
        [(c, done, 1.0, False) for c in "abcde"]
        + [("x", None, 50.0, False), ("y", None, 20.0, False), ("z", None, 20.0, False)],
    )
    steam_list(factory, pid, 3, "13", [("a", done, 1.0, False)] + [(c, None, 1.0, False) for c in "bcd"])
    steam_list(factory, pid, 4, "14", [("a", done, 1.0, False)])
    rows = client.get("/api/v1/completion", headers=headers).json()["almost_there"]
    assert [r["igdb_id"] for r in rows] == [1, 2]
    assert rows[0]["remaining"] == 1 and rows[0]["percent"] == 75 and rows[0]["earned"] == 3 and rows[0]["total"] == 4
    assert rows[0]["next"] == [{"id": "secret", "name": "Hidden achievement", "rarity": 3.0, "hidden": True}]
    assert [n["id"] for n in rows[1]["next"]] == ["x", "y", "z"]


def test_quick_wins_use_main_time_minus_playtime_and_skip_finished_games(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, "Short")
    on_board(factory, pid, 2, "Long")
    on_board(factory, pid, 3, "Done", finish_date=date(2026, 1, 1))
    on_board(factory, pid, 4, "Unknown")
    with factory() as db:
        for igdb_id, hours in ((1, 10), (2, 20), (3, 5)):
            db.get(IGDBGame, igdb_id).ttb_normally = hours * 3600
        db.add(SteamLibraryItem(profile_id=pid, app_id="1", source_title="S", igdb_id=1, playtime_forever=240))
        db.add(PSNLibraryItem(profile_id=pid, title_id="P1", source_title="P", igdb_id=1, playtime_forever=360))
        db.add(SteamLibraryItem(profile_id=pid, app_id="2", source_title="L", igdb_id=2, playtime_forever=60))
        db.commit()
    rows = client.get("/api/v1/completion", headers=headers).json()["quick_wins"]
    assert rows == [
        {"igdb_id": 2, "game_name": "Long", "cover_url": "https://images.igdb.com/2.jpg", "main_hours": 20.0, "played_hours": 1.0, "remaining_hours": 19.0},
    ]  # fmt: skip


def test_closed_games_are_not_suggested(client, factory):
    pid, headers = new_profile(client)
    closed = ("Wishlist", "Finished", "Completed", "Gave up", "Not gonna bother")
    for igdb_id, status in enumerate((*closed, "Playing"), 1):
        on_board(factory, pid, igdb_id, status=status)
        with factory() as db:
            db.get(IGDBGame, igdb_id).ttb_normally = 36000
            db.add(SteamLibraryItem(profile_id=pid, app_id=str(igdb_id), source_title="S", igdb_id=igdb_id))
            db.commit()
    report = client.get("/api/v1/completion", headers=headers).json()
    assert [row["igdb_id"] for row in report["quick_wins"]] == [6]
    assert report["maybe_finished"] == []


def test_maybe_finished_starts_at_played_equals_main_and_leaves_quick_wins(client, factory):
    pid, headers = new_profile(client)
    for igdb_id, name in ((1, "Exact"), (2, "Over"), (3, "Under"), (4, "Done")):
        on_board(factory, pid, igdb_id, name, **({"finish_date": date(2026, 1, 1)} if igdb_id == 4 else {}))
    with factory() as db:
        for igdb_id, minutes in ((1, 600), (2, 1200), (3, 500), (4, 1200)):
            db.get(IGDBGame, igdb_id).ttb_normally = 10 * 3600
            db.add(
                SteamLibraryItem(
                    profile_id=pid, app_id=str(igdb_id), source_title="S", igdb_id=igdb_id, playtime_forever=minutes
                )
            )
        db.commit()
    report = client.get("/api/v1/completion", headers=headers).json()
    with factory() as db:
        card_ids = {c.igdb_id: c.id for c in db.scalars(select(BoardCard))}
    assert report["maybe_finished"] == [
        {"card_id": card_ids[2], "igdb_id": 2, "game_name": "Over", "cover_url": "https://images.igdb.com/2.jpg", "main_hours": 10.0, "played_hours": 20.0},
        {"card_id": card_ids[1], "igdb_id": 1, "game_name": "Exact", "cover_url": "https://images.igdb.com/1.jpg", "main_hours": 10.0, "played_hours": 10.0},
    ]  # fmt: skip
    assert [r["igdb_id"] for r in report["quick_wins"]] == [3]


def test_one_minute_left_is_a_quick_win_not_maybe_finished(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, "Almost")
    with factory() as db:
        db.get(IGDBGame, 1).ttb_normally = 10 * 3600
        db.add(SteamLibraryItem(profile_id=pid, app_id="1", source_title="S", igdb_id=1, playtime_forever=599))
        db.commit()
    report = client.get("/api/v1/completion", headers=headers).json()
    assert [(r["igdb_id"], r["remaining_hours"]) for r in report["quick_wins"]] == [(1, 0.0)]
    assert report["maybe_finished"] == []


def test_maybe_finished_is_limited_to_ten(client, factory):
    pid, headers = new_profile(client)
    for igdb_id in range(1, 13):
        on_board(factory, pid, igdb_id)
    with factory() as db:
        for igdb_id in range(1, 13):
            db.get(IGDBGame, igdb_id).ttb_normally = 3600
            db.add(
                SteamLibraryItem(
                    profile_id=pid,
                    app_id=str(igdb_id),
                    source_title="S",
                    igdb_id=igdb_id,
                    playtime_forever=60 + igdb_id,
                )
            )
        db.commit()
    rows = client.get("/api/v1/completion", headers=headers).json()["maybe_finished"]
    assert [r["igdb_id"] for r in rows] == list(range(12, 2, -1))


def test_pace_counts_the_last_year_and_rounds_months_up(client, factory):
    pid, headers = new_profile(client)
    today = utcnow().date()
    for i in range(6):
        on_board(factory, pid, i + 1, finish_date=today - timedelta(days=30 * i))
    on_board(factory, pid, 7, finish_date=today - timedelta(days=400))
    for i in (8, 9, 10):
        on_board(factory, pid, i)
    pace = client.get("/api/v1/completion", headers=headers).json()["pace"]
    assert pace == {"finished_last_12_months": 6, "per_month": 0.5, "backlog": 3, "months_to_clear": 6}


def test_months_to_clear_is_not_thrown_off_by_float_division(client, factory):
    pid, headers = new_profile(client)
    today = utcnow().date()
    for i in range(8):
        on_board(factory, pid, i + 1, finish_date=today - timedelta(days=10 * i))
    for i in range(21):
        on_board(factory, pid, i + 100)
    pace = client.get("/api/v1/completion", headers=headers).json()["pace"]
    assert (pace["per_month"], pace["backlog"], pace["months_to_clear"]) == (
        0.7,
        21,
        30,
    )


def test_pace_without_finishes_has_no_months_to_clear(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    assert client.get("/api/v1/completion", headers=headers).json()["pace"]["months_to_clear"] is None


def test_burndown_buckets_months_across_the_year_boundary(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, created_at=utc(2025, 11, 20), finish_date=date(2026, 1, 5))
    on_board(factory, pid, 2, created_at=utc(2025, 12, 31, 23), finish_date=date(2025, 12, 31))
    on_board(factory, pid, 3, created_at=utc(2026, 2, 1))
    on_board(factory, pid, 4, created_at=utc(2024, 5, 1))
    on_board(factory, pid, 5, created_at=utc(2024, 5, 1), finish_date=date(2025, 12, 10))
    rows = progress.burndown(factory(), pid, today=date(2026, 2, 14))
    assert len(rows) == 12 and rows[0]["month"] == "2025-03" and rows[-1]["month"] == "2026-02"
    by = {r["month"]: r for r in rows}
    assert by["2025-10"] == {"month": "2025-10", "added": 0, "finished": 0, "backlog": 2}
    assert by["2025-11"] == {"month": "2025-11", "added": 1, "finished": 0, "backlog": 3}
    assert by["2025-12"] == {"month": "2025-12", "added": 1, "finished": 2, "backlog": 2}
    assert by["2026-01"] == {"month": "2026-01", "added": 0, "finished": 1, "backlog": 1}
    assert by["2026-02"] == {"month": "2026-02", "added": 1, "finished": 0, "backlog": 2}
    assert client.get("/api/v1/completion", headers=headers).json()["burndown"][-1]["month"] == utcnow().strftime(
        "%Y-%m"
    )


def test_burndown_goes_down_when_a_game_moves_to_finished(client, factory):
    pid, _ = new_profile(client)
    on_board(factory, pid, 1, created_at=utc(2025, 5, 1))
    on_board(factory, pid, 2, status="Finished", created_at=utc(2025, 5, 1), finish_date=date(2026, 2, 1))
    backlog = [row["backlog"] for row in progress.burndown(factory(), pid, today=date(2026, 2, 14))]
    assert backlog[-3:] == [2, 2, 1]


def test_goals_null_set_and_validation(client, factory):
    pid, headers = new_profile(client)
    year = utcnow().year
    empty = {"goal": None, "done": 0, "expected_by_now": None, "on_track": None}
    assert client.get("/api/v1/goals", headers=headers).json() == {"year": year, "finished": empty, "platinums": empty}
    for bad in (0, 1001, "5", 2.5, True):
        assert client.put("/api/v1/goals", json={"goal_finished_per_year": bad}, headers=headers).status_code == 422
    saved = client.put(
        "/api/v1/goals", json={"goal_finished_per_year": 12, "goal_platinums_per_year": None}, headers=headers
    ).json()
    assert saved["finished"]["goal"] == 12 and saved["platinums"] == empty
    assert client.get("/api/v1/goals", headers=headers).json() == saved


def test_goals_use_the_clients_year_within_a_day_of_utc(client, factory, monkeypatch):
    _, headers = new_profile(client)
    monkeypatch.setattr(upcoming, "today", lambda: date(2027, 1, 1))
    assert client.get("/api/v1/goals?today=2026-12-31", headers=headers).json()["year"] == 2026
    assert client.get("/api/v1/goals?today=2020-01-01", headers=headers).json()["year"] == 2026
    saved = client.put("/api/v1/goals?today=2027-01-01", json={}, headers=headers).json()
    assert saved["year"] == 2027


def test_goals_count_this_year_and_expected_by_now(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, finish_date=date(2026, 2, 1))
    on_board(factory, pid, 2, finish_date=date(2025, 12, 31))
    on_board(factory, pid, 3)
    on_board(factory, pid, 4)

    steam_list(factory, pid, 3, "13", [("a", utc(2025, 6, 1), 1.0, False)])
    steam_list(factory, pid, 4, "14", [("a", utc(2026, 3, 1), 1.0, False)])
    psn_list(factory, pid, 3, "NPWR3", [("p", utc(2026, 4, 1), "platinum", 1.0)])
    with factory() as db:
        profile = db.get(Profile, pid)
        profile.goal_finished_per_year, profile.goal_platinums_per_year = 10, 4
        result = progress.goals(db, profile, today=date(2026, 7, 2))
    assert result["finished"] == {"goal": 10, "done": 1, "expected_by_now": 5.0, "on_track": False}
    assert result["platinums"] == {"goal": 4, "done": 1, "expected_by_now": 2.0, "on_track": False}
    with factory() as db:
        profile = db.get(Profile, pid)
        profile.goal_finished_per_year = 2
        assert progress.goals(db, profile, today=date(2026, 7, 2))["finished"]["on_track"] is True


def test_badge_tiers_are_dated_by_the_nth_event(client, factory):
    pid, headers = new_profile(client)
    for i in range(1, 12):
        on_board(factory, pid, i, finish_date=date(2026, 1, i) if i <= 10 else None, created_at=utc(2026, 1, i))
    badges = {b["id"]: b for b in client.get("/api/v1/badges", headers=headers).json()["badges"]}
    finisher = badges["finisher"]
    assert (finisher["value"], finisher["tier"], finisher["next"], finisher["tiers"]) == (
        10,
        2,
        25,
        [1, 10, 25, 50, 100],
    )
    assert finisher["earned"] == [
        {"tier": 1, "threshold": 1, "earned_at": "2026-01-01T00:00:00+00:00"},
        {"tier": 2, "threshold": 10, "earned_at": "2026-01-10T00:00:00+00:00"},
    ]
    assert (
        badges["collector"]["value"] == 11 and badges["collector"]["tier"] == 0 and badges["collector"]["earned"] == []
    )
    assert badges["platinum"]["value"] == 0


def test_hunter_rare_and_undated_events(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    rows = [(f"a{i}", utc(2026, 1, 1) + timedelta(days=i), 50.0, False) for i in range(97)]
    rows += [("r1", utc(2026, 6, 1), 4.0, False), ("u1", utc(2026, 7, 1), 0.5, False), ("nodate", None, 90.0, False)]
    steam_list(factory, pid, 1, "10", rows)
    with factory() as db:
        db.execute(Achievement.__table__.update().where(Achievement.achievement_id == "nodate").values(earned=True))
        db.commit()
    data = client.get("/api/v1/badges", headers=headers).json()
    badges = {b["id"]: b for b in data["badges"]}
    assert badges["hunter"]["value"] == 100 and badges["hunter"]["earned"][0]["threshold"] == 100
    assert badges["hunter"]["earned"][0]["earned_at"] is None
    assert badges["rare"]["value"] == 2 and badges["rare"]["earned"][0]["earned_at"].startswith("2026-06-01")
    assert badges["ultra_rare"]["value"] == 1
    undated = [m for m in data["milestones"] if m["earned_at"] is None]
    assert undated and data["milestones"][-1]["earned_at"] is None


def test_streak_is_the_longest_run_of_consecutive_months(client, factory):
    pid, headers = new_profile(client)
    days = [date(2025, 11, 5), date(2025, 12, 31), date(2026, 1, 2), date(2026, 3, 1), date(2026, 3, 2)]
    for i, d in enumerate(days, 1):
        on_board(factory, pid, i, finish_date=d)
    streak = next(b for b in client.get("/api/v1/badges", headers=headers).json()["badges"] if b["id"] == "streak")
    assert streak["value"] == 3 and streak["tier"] == 1 and streak["next"] == 6
    assert streak["earned"] == [{"tier": 1, "threshold": 3, "earned_at": "2026-01-01T00:00:00+00:00"}]


def test_two_stores_needs_a_platinum_or_mastered_on_each(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1)
    on_board(factory, pid, 2)
    steam_list(factory, pid, 1, "10", [("a", utc(2026, 1, 1), 1.0, False)])

    def two():
        return next(
            b for b in client.get("/api/v1/badges", headers=headers).json()["badges"] if b["id"] == "two_stores"
        )

    assert (two()["value"], two()["tier"]) == (1, 0)
    psn_list(factory, pid, 2, "NPWR2", [("p", utc(2026, 2, 1), "platinum", 1.0)])
    assert (two()["value"], two()["tier"]) == (2, 1)
    assert two()["earned"][0]["earned_at"].startswith("2026-02-01")
    assert (
        next(b for b in client.get("/api/v1/badges", headers=headers).json()["badges"] if b["id"] == "platinum")[
            "value"
        ]
        == 2
    )


def test_goals_are_in_the_export_(client):
    pid, headers = new_profile(client)
    client.put("/api/v1/goals", json={"goal_finished_per_year": 5}, headers=headers)
    exported = client.get("/api/v1/export.json", headers=headers).json()
    assert exported["goals"] == {"finished_per_year": 5, "platinums_per_year": None}
    for path in ("/completion", "/goals", "/badges"):
        assert client.get(f"/api/v1{path}").status_code == 200


def test_backlog_counts_leave_out_the_statuses_stats_leaves_out(client, factory):
    pid, headers = new_profile(client)
    on_board(factory, pid, 1, created_at=utc(2026, 1, 5))
    for i, status in enumerate(["Wishlist", "Gave up", "Not gonna bother", "Finished", "Completed"], 2):
        on_board(factory, pid, i, status=status, created_at=utc(2026, 1, 5))
    on_board(factory, pid, 10, status="Playlist", created_at=utc(2026, 1, 5))
    on_board(factory, pid, 11, status="Wishlist", created_at=utc(2026, 1, 5), target="endless")
    assert client.get("/api/v1/completion", headers=headers).json()["pace"]["backlog"] == 2
    with factory() as db:
        assert progress.burndown(db, pid, today=date(2026, 3, 1))[-1]["backlog"] == 2

        assert client.get("/api/v1/stats", headers=headers).json()["backlog"]["unknown"] == 2
