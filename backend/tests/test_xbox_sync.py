import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from sqlalchemy import select

from app import ephemeral, runs, xbox
from app.integrations import credentials_for, merge_credentials
from app.models import Achievement, BoardCard, BoardColumn, PlaytimeSnapshot, SyncRun, XboxLibraryItem, utcnow
from tests.fakes import gog_fake_igdb, xbox_legacy_achievement, xbox_one_achievement, xbox_title
from tests.helpers import (
    TickClock,
    assert_steps_equal_one_run,
    profile_of,
    run_in_steps,
    xbox_sign_in,
)
from tests.resume import assert_resumed_sync_equals_one_run

HALO, FABLE, NETFLIX = "219630713", "1297290392", "55"
EARNED = "2026-11-01T12:00:00.0000000Z"
REAL_HTTP_CLIENT = xbox.http_client


@pytest.fixture
def library(xbox, alice, factory, monkeypatch):
    xbox_sign_in(alice, "?link=true")
    xbox.titles = [
        xbox_title(HALO, "Halo 5: Guardians", total=1000, current=2, played="2026-11-20T10:00:00.5Z"),
        xbox_title(FABLE, "Fable II", devices=("Xbox360",), total=400, current=1, played="2026-11-10T10:00:00.5Z"),
        xbox_title(NETFLIX, "Netflix", kind="App", played="2026-11-15T10:00:00.5Z"),
    ]
    xbox.achievements = {
        HALO: [
            xbox_one_achievement(1, "On My Mark", earned_at=EARNED, rarity=0.47),
            xbox_one_achievement(2, "Second", earned_at="2026-11-05T12:00:00.0000000Z", rarity=12.0),
            xbox_one_achievement(3, "Secret", secret=True, rarity=1.5),
        ],
        FABLE: [xbox_legacy_achievement(7, "Good Hero", earned_at="2014-04-12T14:05:02.0000000Z")],
    }
    xbox.minutes = {f"scid-{HALO}": 1220, f"scid-{FABLE}": 300}
    gog_fake_igdb(monkeypatch, {"Halo 5: Guardians": 11, "Fable II": 12})
    return xbox


def run(client, factory):
    response = client.post("/api/v1/sync/xbox")
    assert response.status_code == 202, response.text
    with factory() as db:
        runs.run_sync(db, response.json()["id"])
        row = db.get(SyncRun, response.json()["id"])
        return row.status, row.summary, row.error_message


def items(factory):
    with factory() as db:
        return {row.title_id: row for row in db.scalars(select(XboxLibraryItem))}


def achievement_calls(fake):
    return [url for _, url, _ in fake.calls if "achievements.xboxlive.com" in url]


def test_a_sync_stores_the_played_titles_with_playtime_and_progress(alice, factory, library):
    status, summary, error = run(alice, factory)
    assert (status, error) == ("completed", None)
    assert summary["xbox_items"] == 3 and summary["achievements_checked"] == 2
    assert (summary["matched_by_platform_search"], summary["matched_by_title"]) == (2, 0)
    assert summary["unmatched"] == 0 and summary["skipped_sources"] == []
    rows = items(factory)
    halo, fable, netflix = rows[HALO], rows[FABLE], rows[NETFLIX]
    assert (halo.source_title, halo.app_type, halo.igdb_id, halo.playtime_forever) == (
        "Halo 5: Guardians",
        "game",
        11,
        1220,
    )
    assert (halo.achievements_earned, halo.achievements_total) == (2, 3)
    assert halo.last_achievement_at.date().isoformat() == "2026-11-05" and halo.last_played_at.year == 2026
    assert halo.image_url == f"https://store-images.s-microsoft.com/image/{HALO}"
    assert (fable.achievements_earned, fable.achievements_total, fable.playtime_forever) == (1, 1, 300)
    assert (netflix.app_type, netflix.igdb_id, netflix.achievements_total) == ("other", None, None)
    assert not any(f"scid-{NETFLIX}" in url for _, url, _ in library.calls)


def test_the_achievements_keep_names_icons_unlock_dates_rarity_and_secrets(alice, factory, library):
    run(alice, factory)
    with factory() as db:
        rows = {r.achievement_id: r for r in db.scalars(select(Achievement).where(Achievement.item_key == HALO))}
        assert {r.store for r in rows.values()} == {"xbox"}
        first = rows["1"]
        assert first.earned and first.earned_at.date().isoformat() == "2026-11-01" and first.rarity == 0.47
        assert first.icon_url == "https://images-eds.xboxlive.com/image?id=1" and first.description == "On My Mark done"
        assert not rows["3"].earned and rows["3"].hidden and rows["3"].description == "Do Secret"
    game = alice.get("/api/v1/games/11/achievements").json()
    (listing,) = game["stores"]
    assert listing["store"] == "xbox" and listing["summary"] == {"total": 3, "earned": 2, "locked": 1, "percent": 66}
    assert listing["completion"] is None
    secret = next(a for a in listing["achievements"] if a["id"] == "3")
    assert secret["name"] == "Hidden achievement" and secret["icon_url"] is None


def test_a_title_at_100_percent_is_mastered_and_lands_in_completed(alice, factory, library):
    run(alice, factory)
    (listing,) = alice.get("/api/v1/games/12/achievements").json()["stores"]
    assert listing["completion"] == "mastered"
    cards = {c["igdb_id"]: c for column in alice.get("/api/v1/board").json()["columns"] for c in column["cards"]}
    assert cards[12]["platinum"] is True and cards[11]["platinum"] is False
    assert cards[12]["stores"][0]["perfect"] is True and cards[12]["stores"][0]["trophy_progress"] == 100
    assert cards[11]["stores"][0]["trophy_progress"] == 66 and cards[11]["stores"][0]["platform"] == "Xbox"
    with factory() as db:
        names = {c.id: c.name for c in db.scalars(select(BoardColumn))}
        placed = {card.igdb_id: names[card.column_id] for card in db.scalars(select(BoardCard))}
    assert placed == {11: "Owned", 12: "Completed"}


def test_the_recent_unlocks_and_stats_include_xbox(alice, factory, library):
    run(alice, factory)
    unlocks = alice.get("/api/v1/achievements/recent").json()["unlocks"]
    assert [(u["store"], u["name"]) for u in unlocks] == [
        ("xbox", "Second"),
        ("xbox", "On My Mark"),
        ("xbox", "Good Hero"),
    ]
    stats = alice.get("/api/v1/stats").json()
    assert stats["playtime"]["xbox_minutes"] == 1520 and stats["store_counts"]["xbox"] == 2
    assert stats["achievements"]["total"] == 4 and stats["achievements"]["unlocked"] == 3
    assert stats["perfect_count"] == 1


def test_the_export_lists_xbox_titles_with_their_achievements(alice, factory, library):
    run(alice, factory)
    games = {g["igdb_id"]: g for g in alice.get("/api/v1/export.json").json()["games"]}
    (halo,) = games[11]["xbox"]
    assert halo["title"] == "Halo 5: Guardians" and halo["playtime_minutes"] == 1220
    assert halo["achievements_earned"] == 2 and len(halo["achievements"]) == 3


def test_playtime_snapshots_feed_the_activity(alice, factory, library):
    run(alice, factory)
    with factory() as db:
        snapshots = {
            s.item_key: s.playtime_minutes
            for s in db.scalars(select(PlaytimeSnapshot).where(PlaytimeSnapshot.store == "xbox"))
        }
    assert snapshots == {HALO: 1220, FABLE: 300}


def test_a_title_first_read_on_a_later_sync_does_not_add_its_lifetime_playtime(alice, factory, library, monkeypatch):
    monkeypatch.setattr(xbox, "DETAIL_LIMIT", 1)
    run(alice, factory)
    run(alice, factory)
    with factory() as db:
        fable = db.scalars(select(PlaytimeSnapshot).where(PlaytimeSnapshot.item_key == FABLE)).all()
    assert [s.playtime_minutes for s in fable] == [300]


def test_a_title_new_since_the_last_sync_starts_from_zero(alice, factory, library):
    library.titles = library.titles[:1]
    run(alice, factory)
    library.titles = [*library.titles, xbox_title("9", "New", total=10, current=1)]
    library.minutes["scid-9"] = 40
    run(alice, factory)
    with factory() as db:
        new = db.scalars(select(PlaytimeSnapshot).where(PlaytimeSnapshot.item_key == "9")).all()
    assert sorted(s.playtime_minutes for s in new) == [0, 40]


def test_an_unchanged_title_is_not_read_again_and_a_changed_one_is(alice, factory, library):
    run(alice, factory)
    library.calls.clear()
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_checked"] == 0
    assert achievement_calls(library) == [] and not any("userstats" in url for _, url, _ in library.calls)
    library.titles[0]["titleHistory"]["lastTimePlayed"] = "2026-11-28T10:00:00.5Z"
    library.minutes[f"scid-{HALO}"] = 1300
    library.achievements[HALO][2] = xbox_one_achievement(3, "Secret", earned_at="2026-11-28T09:00:00.0000000Z")
    library.calls.clear()
    assert run(alice, factory)[1]["achievements_checked"] == 1
    row = items(factory)[HALO]
    assert (row.playtime_forever, row.achievements_earned) == (1300, 3)
    assert len(achievement_calls(library)) == 1


def test_a_big_library_is_read_over_several_syncs_newest_first(alice, factory, library, monkeypatch):
    monkeypatch.setattr(xbox, "DETAIL_LIMIT", 1)
    assert run(alice, factory)[1]["achievements_checked"] == 1
    assert items(factory)[HALO].playtime_forever == 1220 and items(factory)[FABLE].playtime_forever is None
    assert run(alice, factory)[1]["achievements_checked"] == 1
    assert items(factory)[FABLE].playtime_forever == 300


def test_a_rate_limit_ends_the_reading_and_the_title_is_retried_next_time(alice, factory, library):
    library.failing["userstats"] = 429
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_checked"] == 0
    assert summary["skipped_sources"] == [
        {"source": "title details", "error": "Xbox playtime was rate limited by Xbox Live"}
    ]
    assert items(factory)[HALO].raw_data.get("read") != items(factory)[HALO].raw_data["latest"]
    del library.failing["userstats"]
    assert run(alice, factory)[1]["achievements_checked"] == 2
    assert items(factory)[HALO].playtime_forever == 1220


def test_one_failing_title_does_not_stop_the_others(alice, factory, library):
    library.failing[f"achievements:{HALO}"] = 500
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_failed"] == 1 and summary["achievements_checked"] == 1
    assert items(factory)[FABLE].achievements_total == 1 and items(factory)[HALO].achievements_total is None


def test_a_playtime_error_keeps_the_achievements_of_the_title(alice, factory, library):
    library.failing[f"userstats:scid-{HALO}"] = 500
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_checked"] == 2 and summary["achievements_failed"] == 0
    halo = items(factory)[HALO]
    assert halo.playtime_forever is None and halo.achievements_total == 3


def test_a_title_xbox_refuses_for_good_leaves_the_queue(alice, factory, library):
    library.failing[f"achievements:{HALO}"] = 404
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_failed"] == 1 and summary["achievements_checked"] == 1
    library.calls.clear()
    assert run(alice, factory)[1]["achievements_checked"] == 0
    assert achievement_calls(library) == []


def test_a_refused_achievement_list_keeps_the_playtime_and_the_title_leaves_the_queue(alice, factory, library):
    library.failing[f"achievements:{HALO}"] = 404
    run(alice, factory)
    halo = items(factory)[HALO]
    assert halo.playtime_forever == 1220 and halo.achievements_total is None
    assert halo.raw_data["failed"] is True and halo.raw_data["read"] == halo.raw_data["latest"]


def test_a_failed_playtime_read_keeps_the_achievements_and_retries_the_title_last(alice, factory, library):
    library.failing[f"userstats:scid-{HALO}"] = 500
    run(alice, factory)
    halo = items(factory)[HALO]
    assert halo.achievements_total == 3
    assert halo.raw_data["failed"] is True and halo.raw_data.get("read") != halo.raw_data["latest"]
    del library.failing[f"userstats:scid-{HALO}"]
    assert run(alice, factory)[1]["achievements_checked"] == 1
    halo = items(factory)[HALO]
    assert halo.playtime_forever == 1220 and halo.raw_data["failed"] is False


def test_a_new_title_whose_playtime_failed_still_starts_from_zero(alice, factory, library):
    library.titles = library.titles[:1]
    run(alice, factory)
    library.titles = [*library.titles, xbox_title("9", "New", total=10, current=1)]
    library.minutes["scid-9"] = 40
    library.failing["userstats:scid-9"] = 500
    run(alice, factory)
    del library.failing["userstats:scid-9"]
    run(alice, factory)
    with factory() as db:
        new = db.scalars(select(PlaytimeSnapshot).where(PlaytimeSnapshot.item_key == "9")).all()
    assert sorted(s.playtime_minutes for s in new) == [0, 40]


def test_playing_a_title_again_clears_its_failed_mark(alice, factory, library):
    library.failing[f"achievements:{HALO}"] = 404
    run(alice, factory)
    assert items(factory)[HALO].raw_data["failed"] is True
    library.titles[0]["titleHistory"]["lastTimePlayed"] = "2026-11-28T10:00:00.5Z"
    del library.failing[f"achievements:{HALO}"]
    run(alice, factory)
    assert items(factory)[HALO].raw_data["failed"] is False


def test_a_title_that_failed_before_waits_behind_the_others(alice, factory, library, monkeypatch):
    monkeypatch.setattr(xbox, "DETAIL_LIMIT", 1)
    library.failing[f"achievements:{HALO}"] = 500
    assert run(alice, factory)[1]["achievements_failed"] == 1
    assert run(alice, factory)[1]["achievements_checked"] == 1
    assert items(factory)[FABLE].achievements_total == 1


def test_an_empty_achievement_list_does_not_wipe_the_stored_one(alice, factory, library):
    run(alice, factory)
    library.titles[0]["titleHistory"]["lastTimePlayed"] = "2026-11-28T10:00:00.5Z"
    library.achievements[HALO] = []
    assert run(alice, factory)[1]["achievements_checked"] == 1
    assert (items(factory)[HALO].achievements_total, items(factory)[HALO].achievements_earned) == (3, 2)
    with factory() as db:
        assert db.scalars(select(Achievement).where(Achievement.item_key == HALO)).all()


def test_a_title_without_achievements_is_stored_without_a_list(alice, factory, library):
    library.titles = [xbox_title("77", "Indie", total=0, current=0)]
    library.titles[0]["achievement"] = {"currentAchievements": 0, "totalAchievements": 0, "totalGamerscore": 0}
    run(alice, factory)
    assert achievement_calls(library) == []
    assert items(factory)["77"].achievements_total is None


def test_an_unmatched_game_is_listed_for_manual_matching(alice, factory, library, monkeypatch):
    gog_fake_igdb(monkeypatch, {})
    status, summary, _ = run(alice, factory)
    assert summary["unmatched"] == 2
    listed = alice.get("/api/v1/sync/xbox/unmatched").json()["items"]
    assert sorted(i["title"] for i in listed) == ["Fable II", "Halo 5: Guardians"]
    items_out = alice.get("/api/v1/sync/xbox/items").json()["items"]
    assert items_out[0]["title_id"] and {i["title"]: i["trophy_progress"] for i in items_out}["Halo 5: Guardians"] == 66


def test_sync_before_connecting_says_to_link_xbox(xbox, alice):
    response = alice.post("/api/v1/sync/xbox")
    assert response.status_code == 409 and "Link Xbox" in response.json()["detail"]


def test_an_expired_access_token_is_refreshed_and_the_new_refresh_token_kept(alice, factory, library):
    pid = profile_of(factory, alice)
    with factory() as db:
        merge_credentials(db, pid, "xbox", {"access_expires_at": (utcnow() - timedelta(minutes=5)).isoformat()})
    assert run(alice, factory)[0] == "completed"
    refresh = next(
        kw for _, url, kw in library.calls if "oauth20_token" in url and kw["data"]["grant_type"] == "refresh_token"
    )
    assert refresh["data"]["refresh_token"] == "refresh-1" and refresh["data"]["client_secret"]
    with factory() as db:
        creds = credentials_for(db, pid, "xbox")
    assert creds["refresh_token"] == "refresh-2" and creds["access_token"] == "access-2"
    assert next(kw for _, url, kw in library.calls if "titlehub" in url)["headers"]["Authorization"].startswith(
        "XBL3.0 x="
    )


def test_a_rejected_refresh_token_asks_to_reconnect_and_stops_the_automatic_sync(alice, factory, library):
    pid = profile_of(factory, alice)
    with factory() as db:
        merge_credentials(db, pid, "xbox", {"access_expires_at": (utcnow() - timedelta(minutes=5)).isoformat()})
    library.token_error = (400, "invalid_grant")
    status, _, error = run(alice, factory)
    assert status == "failed" and error == xbox.EXPIRED
    xbox_status = alice.get("/api/v1/integrations").json()["xbox"]
    assert xbox_status["needs_reconnect"] is True and xbox_status["configured"] is False
    assert alice.post("/api/v1/sync/xbox").status_code == 409
    library.token_error = None
    xbox_sign_in(alice, "?link=true")
    assert alice.get("/api/v1/integrations").json()["xbox"]["configured"] is True
    assert run(alice, factory)[0] == "completed"


def test_removing_the_server_setup_stops_the_xbox_sync(alice, factory, library, settings_env):
    settings_env(xbox_client_id="", xbox_client_secret="")
    assert alice.get("/api/v1/integrations").json()["xbox"]["configured"] is False
    assert alice.post("/api/v1/sync/xbox").status_code == 409


def test_an_xsts_refusal_during_a_sync_shows_its_message(alice, factory, library):
    library.xsts_error = 2148916233
    status, _, error = run(alice, factory)
    assert status == "failed" and "no Xbox profile" in error
    assert alice.get("/api/v1/integrations").json()["xbox"]["needs_reconnect"] is False


def test_no_played_titles_leaves_a_note(alice, factory, library):
    library.titles = []
    assert run(alice, factory)[1]["note"] == xbox.NO_DATA_NOTE


def test_an_empty_achievement_list_over_a_stored_one_is_read_again_later(alice, factory, library):
    run(alice, factory)
    library.titles[0]["titleHistory"]["lastTimePlayed"] = "2026-11-28T10:00:00.5Z"
    library.achievements[HALO] = []
    run(alice, factory)
    raw = items(factory)[HALO].raw_data
    assert raw["read"] != raw["latest"] and raw["failed"] is True


def test_a_sync_in_one_item_steps_equals_an_unlimited_sync(alice, factory, library):
    assert_steps_equal_one_run(factory, "xbox", profile_of(factory, alice), XboxLibraryItem)


def test_a_resumed_sync_in_one_item_steps_equals_an_unlimited_one(alice, factory, library):
    before = list(library.titles)

    def set_store(changed):
        library.failing.pop(f"achievements:{HALO}", None)
        library.titles = before
        if changed:
            library.titles = [
                xbox_title(HALO, "Halo 5: Guardians", total=1000, current=3, played="2026-12-01T10:00:00.5Z"),
                xbox_title("77", "Forza", total=100, current=1, played="2026-11-25T10:00:00.5Z"),
                xbox_title(NETFLIX, "Netflix", kind="App", played="2026-11-15T10:00:00.5Z"),
            ]
            library.achievements["77"] = [xbox_one_achievement(1, "Lap", earned_at=EARNED)]
            library.minutes["scid-77"] = 60
            library.failing[f"achievements:{HALO}"] = 500

    assert_resumed_sync_equals_one_run(factory, "xbox", profile_of(factory, alice), set_store, XboxLibraryItem)


def sign_ins(fake):
    return sum("xsts.auth.xboxlive.com" in url for _, url, _ in fake.calls)


def test_the_steps_of_a_sync_sign_in_once(alice, factory, library):
    signed_in_before = sign_ins(library)
    steps = run_in_steps(factory, alice.post("/api/v1/sync/xbox").json()["id"], 1.5)
    assert steps > 3 and sign_ins(library) == signed_in_before + 1


def test_a_rejected_cached_sign_in_is_replaced_once(alice, factory, library, monkeypatch):
    assert run(alice, factory)[0] == "completed"
    signed_in = sign_ins(library)
    ephemeral_key = xbox._session_key(profile_of(factory, alice))
    assert ephemeral.peek(ephemeral_key)
    real_get = xbox.api_get
    rejected = []

    def reject_first_cached_call(session, *args, **kwargs):
        if not rejected:
            rejected.append(session)
            raise xbox.XboxHttpError("rejected", 401)
        return real_get(session, *args, **kwargs)

    monkeypatch.setattr(xbox, "api_get", reject_first_cached_call)
    assert run(alice, factory)[0] == "completed"
    assert sign_ins(library) == signed_in + 1


def many_titles(library, count):
    ids = [str(1000 + n) for n in range(count)]
    library.titles = [
        xbox_title(title_id, f"Game {title_id}", total=10, current=1, played=f"2026-11-{28 - n:02d}T10:00:00.5Z")
        for n, title_id in enumerate(ids)
    ]
    library.achievements = {title_id: [xbox_one_achievement(1, "One", earned_at=EARNED)] for title_id in ids}
    library.minutes = {f"scid-{title_id}": int(title_id) for title_id in ids}
    return ids


def test_titles_are_read_in_parallel_within_the_worker_limit(alice, factory, library, monkeypatch):
    many_titles(library, 20)
    real_get, lock, active, peaks = xbox.api_get, threading.Lock(), [], []

    def slow_get(*args, **kwargs):
        with lock:
            active.append(1)
            peaks.append(len(active))
        time.sleep(0.02)
        with lock:
            active.pop()
        return real_get(*args, **kwargs)

    monkeypatch.setattr(xbox, "api_get", slow_get)
    assert run(alice, factory)[1]["achievements_checked"] == 20
    assert 1 < max(peaks) <= xbox.PARALLEL_READS


def test_answers_out_of_order_are_stored_in_steps_like_in_one_run(alice, factory, library, monkeypatch):
    ids = many_titles(library, 9)
    real_get = xbox.api_get

    def uneven_get(session, url, *args, **kwargs):
        time.sleep(0.03 if ids[0] in url else 0)
        return real_get(session, url, *args, **kwargs)

    monkeypatch.setattr(xbox, "api_get", uneven_get)
    assert_steps_equal_one_run(factory, "xbox", profile_of(factory, alice), XboxLibraryItem)


def test_a_paused_reading_shows_how_many_titles_are_done(alice, factory, library):
    many_titles(library, 9)
    run_id = alice.post("/api/v1/sync/xbox").json()["id"]
    clock, seen = TickClock(), []
    with factory() as db:
        while (row := db.get(SyncRun, run_id, populate_existing=True)).status != "completed":
            if row.progress_stage == "Reading achievements and playtime":
                seen.append((row.progress_done, row.progress_total))
            claimed = runs.claim(db, run_id=run_id)
            runs.advance(db, claimed.run_id, claimed.token, 3.5, clock)
    assert len(seen) > 1 and {total for _, total in seen} == {9}
    assert [done for done, _ in seen] == sorted({done for done, _ in seen})


def test_an_expired_sign_in_during_parallel_reads_signs_in_again_once(alice, factory, library, monkeypatch):
    many_titles(library, 12)
    real_get, expired = xbox.api_get, []

    def expiring_get(session, url, *args, **kwargs):
        if "titlehub" not in url:
            expired[1:] or expired.append(session)
            if session is expired[0]:
                raise xbox.XboxHttpError("expired", 401)
        return real_get(session, url, *args, **kwargs)

    signed_in = sign_ins(library)
    monkeypatch.setattr(xbox, "api_get", expiring_get)
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_checked"] == 12 and summary["achievements_failed"] == 0
    assert sign_ins(library) == signed_in + 2
    assert all(row.playtime_forever == int(title_id) for title_id, row in items(factory).items())


def test_a_rate_limit_keeps_the_earlier_titles_and_stops_the_later_ones(alice, factory, library):
    ids = many_titles(library, 12)
    library.failing[f"userstats:scid-{ids[2]}"] = 429
    status, summary, _ = run(alice, factory)
    assert status == "completed" and summary["achievements_checked"] == 2
    assert len(summary["skipped_sources"]) == 1
    stored = items(factory)
    assert [title_id for title_id in ids if stored[title_id].achievements_total] == ids[:2]


def test_the_reading_client_keeps_no_cookies_between_accounts():
    sent = []

    def answer(request):
        sent.append(request.headers.get("cookie"))
        return httpx.Response(200, headers={"set-cookie": "session=alice; Domain=login.live.com; Path=/"})

    with REAL_HTTP_CLIENT(transport=httpx.MockTransport(answer)) as client:
        xbox._request("POST", xbox.TOKEN_URL, client)
        xbox._request("POST", xbox.TOKEN_URL, client)
    assert sent == [None, None]


@pytest.fixture
def droppable_server(library, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def setup(self):
            super().setup()
            self.generation = self.server.generation

        def do_GET(self):
            if self.generation != self.server.generation:
                self.close_connection = True
                return
            url = urlsplit(self.path)
            answer = library.request("GET", f"https:/{url.path}", params=dict(parse_qsl(url.query)))
            self.send_response(answer.status_code)
            self.send_header("Content-Length", str(len(answer.content)))
            self.end_headers()
            self.wfile.write(answer.content)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.generation = 0
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(xbox, "http_client", REAL_HTTP_CLIENT)
    monkeypatch.setattr(xbox, "ACHIEVEMENTS_URL", f"{base}/achievements.xboxlive.com")
    monkeypatch.setattr(xbox, "USERSTATS_URL", f"{base}/userstats.xboxlive.com")
    yield server
    server.shutdown()
    server.server_close()


def test_a_connection_closed_between_two_steps_fails_no_title(alice, factory, library, droppable_server):
    many_titles(library, 12)
    run_id = alice.post("/api/v1/sync/xbox").json()["id"]
    clock = TickClock()
    with factory() as db:
        while (row := db.get(SyncRun, run_id, populate_existing=True)).status in ("queued", "running"):
            claimed = runs.claim(db, run_id=run_id)
            runs.advance(db, claimed.run_id, claimed.token, 3.5, clock)
            droppable_server.generation += 1
    assert row.status == "completed", row.error_message
    assert row.summary["achievements_checked"] == 12 and row.summary["achievements_failed"] == 0
    assert all(item.playtime_forever == int(title_id) for title_id, item in items(factory).items())


def test_a_newly_linked_account_does_not_use_the_old_cached_sign_in(alice, factory, library):
    assert run(alice, factory)[0] == "completed"
    assert alice.delete("/api/auth/xbox").status_code == 204
    library.xuid = "2535400000000002"
    xbox_sign_in(alice, "?link=true")
    assert run(alice, factory)[0] == "completed"
    history = [url for _, url, _ in library.calls if "titlehistory" in url]
    assert f"xuid({library.xuid})" in history[-1]


def test_a_mastered_game_not_yet_read_lands_in_completed(alice, factory, library, monkeypatch):
    monkeypatch.setattr(xbox, "DETAIL_LIMIT", 0)
    library.titles[1] = xbox_title(FABLE, "Fable II", devices=("Xbox360",), total=400, current=40)
    run(alice, factory)
    columns = {
        card["game"]["name"]: column["name"]
        for column in alice.get("/api/v1/board").json()["columns"]
        for card in column["cards"]
    }
    assert columns == {"G11": "Owned", "G12": "Completed"}


def test_a_stats_answer_without_minutes_keeps_the_stored_playtime(alice, factory, library):
    run(alice, factory)
    library.titles[0]["titleHistory"]["lastTimePlayed"] = "2026-11-28T10:00:00.5Z"
    del library.minutes[f"scid-{HALO}"]
    run(alice, factory)
    assert items(factory)[HALO].playtime_forever == 1220
