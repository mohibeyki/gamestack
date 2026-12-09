"""Nintendo as a connected account and a store: login state, linking, reconnect, and the play history sync."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fakehttp import Router
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import nintendo, runs, util
from app.integrations import credentials_for
from app.models import BoardCard, IntegrationCredential, NintendoAccount, NintendoLibraryItem, SyncRun
from tests.fakes import gog_fake_igdb
from tests.helpers import (
    alembic,
    assert_steps_equal_one_run,
    expire_ephemeral_state,
    new_profile,
    profile_of,
    raw,
    table_exists,
)

SESSION = "session-token-aaaa1111"
CODE = "code-cccc3333"
DEVICE = "DEVICEID0123456789"
MARIO = "0100152000022000"
ANIMAL = "01006F8002326000"
UNNAMED = "0100AAAA00000000"
TAKEN = "This Nintendo account is already connected to another Gamestack account"


def link_for(code=CODE):
    return f"npf{nintendo.CLIENT_ID}://auth#session_token_code={code}&state=x"


def id_token(sub="NINTENDOACCOUNT1"):
    body = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


def played(app_id, title, minutes):
    return {"meta": {"applicationId": app_id, "title": title}, "playingTime": minutes}


def day(date, *games):
    return {"date": date, "players": [{"playedGames": list(games)}]}


def month(*days):
    """days: (date, {app id: minutes})"""
    return {
        "summary": {
            "overall": {
                "dailyStats": [
                    {"date": d, "games": {a: {"totalTime": m} for a, m in games.items()}} for d, games in days
                ]
            }
        }
    }


class Nintendo(Router):
    def __init__(self, monkeypatch):
        super().__init__(monkeypatch)
        self.sub = "NINTENDOACCOUNT1"
        self.nickname = "Mohi"
        self.token_status = 200
        self.daily: list = []
        self.months: dict[tuple[int, int], dict] = {}
        self.known: list = []
        self.on("POST", "/api/session_token", {"session_token": SESSION})
        self.on("POST", "/api/token", self.token)
        self.on("GET", "users/me", lambda kw: {"id": self.sub, "nickname": self.nickname})
        self.on("GET", "fetchOwnedDevices", {"ownedDevices": [{"deviceId": DEVICE}]})
        self.on("GET", "fetchDailySummaries", lambda kw: {"dailySummaries": self.daily})
        self.on(
            "GET",
            "fetchLatestMonthlySummary",
            lambda kw: {"available": [{"year": y, "month": m} for y, m in sorted(self.months, reverse=True)]},
        )
        self.on(
            "GET", "fetchMonthlySummary", lambda kw: self.months[(kw["params"]["year"], int(kw["params"]["month"]))]
        )
        self.on("GET", "fetchParentalControlSetting", lambda kw: {"whitelistedApplicationList": self.known})

    def token(self, kwargs):
        if self.token_status != 200:
            return httpx.Response(self.token_status, json={"error": "invalid_grant"})
        return {"id_token": id_token(self.sub), "access_token": "access-1"}


@pytest.fixture
def fake(monkeypatch):
    return Nintendo(monkeypatch)


def connect(client, code=CODE):
    login = client.get("/api/v1/integrations/nintendo/login")
    assert login.status_code == 200
    return client.put("/api/v1/integrations/nintendo", json={"link": link_for(code)})


def links(factory):
    with factory() as db:
        return db.scalars(select(NintendoAccount).order_by(NintendoAccount.id)).all()


def nintendo_connection(client):
    return client.get("/api/auth/me").json()["user"]["connections"]["nintendo"]


def test_login_keeps_the_verifier_on_the_server_and_connect_uses_it(alice, factory, fake):
    url = alice.get("/api/v1/integrations/nintendo/login").json()["login_url"]
    challenge = parse_qs(urlsplit(url).query)["session_token_code_challenge"][0]
    response = alice.put("/api/v1/integrations/nintendo", json={"link": link_for()})
    assert response.json() == {"configured": True, "nickname": "Mohi"}
    sent = next(kw for _, u, kw in fake.calls if u.endswith("/api/session_token"))["data"]
    digest = hashlib.sha256(sent["session_token_code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == challenge
    assert sent["session_token_code"] == CODE
    assert SESSION not in response.text and SESSION not in alice.get("/api/auth/me").text
    assert SESSION not in alice.get("/api/v1/integrations").text
    pid = profile_of(factory, alice)
    with factory() as db:
        assert credentials_for(db, pid, "nintendo")["session_token"] == SESSION
        assert SESSION not in db.scalar(select(IntegrationCredential.encrypted_payload))
    (link,) = links(factory)
    assert (link.nintendo_account_id, link.nickname) == ("NINTENDOACCOUNT1", "Mohi")
    me = nintendo_connection(alice)
    assert me["nickname"] == "Mohi" and me["linked_at"] and me["needs_reconnect"] is False


def test_the_login_is_used_once_and_needs_a_started_login(alice, fake):
    assert alice.put("/api/v1/integrations/nintendo", json={"link": link_for()}).status_code == 502
    connect(alice)
    again = alice.put("/api/v1/integrations/nintendo", json={"link": link_for()})
    assert again.status_code == 502 and "expired" in again.json()["detail"]


def test_a_login_expires(alice, fake):
    alice.get("/api/v1/integrations/nintendo/login")
    expire_ephemeral_state()
    assert alice.put("/api/v1/integrations/nintendo", json={"link": link_for()}).status_code == 502


def test_a_link_without_a_code_is_refused_and_keeps_the_login(alice, fake):
    alice.get("/api/v1/integrations/nintendo/login")
    assert alice.put("/api/v1/integrations/nintendo", json={"link": "https://example.com"}).status_code == 400
    assert alice.put("/api/v1/integrations/nintendo", json={"link": link_for()}).status_code == 200


def test_a_login_belongs_to_one_profile(alice, bob, fake):
    alice.get("/api/v1/integrations/nintendo/login")
    assert bob.put("/api/v1/integrations/nintendo", json={"link": link_for()}).status_code == 502


def test_a_second_user_cannot_take_a_linked_account(alice, bob, factory, fake):
    assert connect(alice).status_code == 200
    taken = connect(bob)
    assert taken.status_code == 409 and taken.json()["detail"] == TAKEN
    assert len(links(factory)) == 1
    with factory() as db:
        count = (
            select(func.count()).select_from(IntegrationCredential).where(IntegrationCredential.platform == "nintendo")
        )
        assert db.scalar(count) == 1
    assert nintendo_connection(bob) is None
    assert alice.delete("/api/v1/integrations/nintendo").status_code == 204
    assert connect(bob).status_code == 200


def test_me_lists_no_connection_before_connecting(alice):
    assert alice.get("/api/auth/me").json()["user"]["connections"]["nintendo"] is None
    assert alice.get("/api/v1/integrations").json()["nintendo"] == {
        "configured": False,
        "nickname": None,
        "needs_reconnect": False,
    }


def test_disconnect_removes_the_token_and_the_link(alice, factory, fake):
    connect(alice)
    pid = profile_of(factory, alice)
    assert alice.delete("/api/v1/integrations/nintendo").status_code == 204
    assert links(factory) == []
    with factory() as db:
        assert credentials_for(db, pid, "nintendo") == {}
    assert nintendo_connection(alice) is None


def test_none_mode_connects_without_a_link(client, factory, fake):
    assert connect(client).json() == {"configured": True, "nickname": "Mohi"}
    assert links(factory) == []
    assert client.get("/api/v1/integrations").json()["nintendo"]["configured"] is True


def test_the_nickname_is_optional(client, fake):
    fake.routes = [r for r in fake.routes if "users/me" not in r[1]]
    assert connect(client).json() == {"configured": True, "nickname": None}


def test_the_migration_adds_the_tables_to_a_populated_database(new_schema):
    url = new_schema()
    alembic(url, "upgrade", "0030_gog_accounts")
    with raw(url) as con:
        con.execute("INSERT INTO users (id, display_name, created_at) VALUES (1, 'Me', '2026-01-01')")
    alembic(url, "upgrade", "head")
    insert = (
        "INSERT INTO nintendo_accounts (user_id, nintendo_account_id, nickname, linked_at) "
        "VALUES (?, ?, 'me', '2026-01-01')"
    )
    with raw(url) as con:
        con.execute(insert, (1, "9"))
    with pytest.raises(IntegrityError):
        with raw(url) as con:
            con.execute(insert, (1, "8"))
    with raw(url) as con:
        con.execute("DELETE FROM users WHERE id = 1")
        assert con.execute("SELECT COUNT(*) FROM nintendo_accounts").fetchone() == (0,)  # ON DELETE CASCADE
        assert con.execute("SELECT COUNT(*) FROM nintendo_library_items").fetchone() == (0,)
    alembic(url, "downgrade", "0030_gog_accounts")
    assert not table_exists(url, "nintendo_accounts")
    assert not table_exists(url, "nintendo_library_items")


# ---------------------------------------------------------------------------------------------------
# sync


def run(client, factory):
    response = client.post("/api/v1/sync/nintendo")
    assert response.status_code == 202, response.text
    with factory() as db:
        runs.run_sync(db, response.json()["id"])
        row = db.get(SyncRun, response.json()["id"])
        return row.status, row.summary, row.error_message


def items(factory):
    with factory() as db:
        return {row.title_id: row for row in db.scalars(select(NintendoLibraryItem))}


@pytest.fixture
def library(client, factory, fake, monkeypatch):
    """A connected account whose consoles played Mario Kart in two months and the last days, and Animal Crossing once."""
    fake.daily = [
        day("2026-11-28", played(MARIO, "Mario Kart 8 Deluxe", 90)),
        day("2026-11-27", played(MARIO, "Mario Kart 8 Deluxe", 30)),
    ]
    fake.months = {
        (2026, 11): month(("2026-11-27", {MARIO: 30}), ("2026-11-10", {MARIO: 60})),
        (2026, 10): month(("2026-10-03", {MARIO: 60, ANIMAL: 30, UNNAMED: 15})),
    }
    fake.known = [{"applicationId": ANIMAL, "title": "Animal Crossing: New Horizons", "imageUri": "x"}]
    connect(client)
    searches = []
    gog_fake_igdb(monkeypatch, {"Mario Kart 8 Deluxe": 11, "Animal Crossing: New Horizons": 12}, searches=searches)
    return fake


def test_a_sync_merges_daily_and_monthly_play_and_makes_cards(client, factory, library):
    status, summary, error = run(client, factory)
    assert (status, error) == ("completed", None)
    rows = items(factory)
    mario = rows[MARIO]
    # 90 (daily 28th) + 30 (the 27th, in the daily and the monthly list: once) + 60 (10th) + 60 (Oct 3rd)
    assert mario.playtime_forever == 240
    assert mario.source_title == "Mario Kart 8 Deluxe"
    assert (mario.first_played_at.date().isoformat(), mario.last_played_at.date().isoformat()) == (
        "2026-10-03",
        "2026-11-28",
    )
    assert rows[ANIMAL].source_title == "Animal Crossing: New Horizons" and rows[ANIMAL].playtime_forever == 30
    assert rows[UNNAMED].source_title == UNNAMED and rows[UNNAMED].igdb_id is None
    assert summary["nintendo_items"] == 3 and summary["unnamed"] == 1 and summary["unmatched"] == 1
    assert mario.igdb_id == 11 and rows[ANIMAL].igdb_id == 12 and "note" not in summary
    with factory() as db:
        assert {c.igdb_id for c in db.scalars(select(BoardCard))} == {11, 12}
    board = client.get("/api/v1/board").json()
    stores = {card["igdb_id"]: card["stores"] for column in board["columns"] for card in column["cards"]}
    assert stores[11][0]["platform"] == "Nintendo"
    assert stores[11][0]["playtime_forever"] == 240 and stores[11][0]["last_played_at"].startswith("2026-11-28")


def test_a_second_sync_never_double_counts_or_shrinks(client, factory, library):
    run(client, factory)
    run(client, factory)
    assert items(factory)[MARIO].playtime_forever == 240
    library.months.pop((2026, 10))  # October dropped out of Nintendo's window
    run(client, factory)
    mario = items(factory)[MARIO]
    assert mario.playtime_forever == 240
    assert mario.first_played_at.date().isoformat() == "2026-10-03"
    assert items(factory)[ANIMAL].playtime_forever == 30


def test_new_play_after_old_months_dropped_is_added(client, factory, library):
    run(client, factory)
    library.months.pop((2026, 10))
    library.daily = [day("2026-11-29", played(MARIO, "Mario Kart 8 Deluxe", 20))] + library.daily
    run(client, factory)
    assert items(factory)[MARIO].playtime_forever == 260
    assert items(factory)[MARIO].last_played_at.date().isoformat() == "2026-11-29"


def test_a_day_that_grows_is_updated_not_added(client, factory, library):
    run(client, factory)
    library.daily[0] = day("2026-11-28", played(MARIO, "Mario Kart 8 Deluxe", 120))
    run(client, factory)
    assert items(factory)[MARIO].playtime_forever == 270


def test_a_name_that_shows_up_later_is_matched_on_the_next_sync(client, factory, library):
    run(client, factory)
    library.known.append({"applicationId": UNNAMED, "title": "Mario Kart 8 Deluxe"})
    status, summary, _ = run(client, factory)
    assert status == "completed" and summary["unnamed"] == 0
    assert items(factory)[UNNAMED].source_title == "Mario Kart 8 Deluxe"


def test_no_play_data_finishes_ok_with_a_note(client, factory, fake, monkeypatch):
    connect(client)
    gog_fake_igdb(monkeypatch, {})
    status, summary, error = run(client, factory)
    assert (status, error) == ("completed", None)
    assert (
        summary["nintendo_items"] == 0
        and "paired" in summary["note"]
        and summary["note"].startswith("no play data yet")
    )


def test_no_play_data_when_the_summaries_are_missing(client, factory, fake, monkeypatch):
    connect(client)
    gog_fake_igdb(monkeypatch, {})
    fake.routes = [r for r in fake.routes if "fetchDailySummaries" not in r[1]]
    status, summary, _ = run(client, factory)
    assert status == "completed" and summary["note"] and summary["skipped_sources"][0]["source"] == "daily summaries"


def test_no_linked_console_fails_with_a_clear_message(client, factory, fake, monkeypatch):
    connect(client)
    gog_fake_igdb(monkeypatch, {})
    fake.routes = [r for r in fake.routes if "fetchOwnedDevices" not in r[1]]
    status, _, error = run(client, factory)
    assert status == "failed" and "Parental Controls" in error


def test_a_rejected_session_token_asks_to_reconnect(alice, factory, fake, monkeypatch):
    connect(alice)
    gog_fake_igdb(monkeypatch, {})
    fake.token_status = 400
    response = alice.post("/api/v1/sync/nintendo")
    with factory() as db:
        runs.run_sync(db, response.json()["id"])
        row = db.get(SyncRun, response.json()["id"])
        assert row.status == "failed" and "link the account again" in row.error_message
    me = nintendo_connection(alice)
    assert me["needs_reconnect"] is True and me["nickname"] == "Mohi"
    assert alice.get("/api/v1/integrations").json()["nintendo"] == {
        "configured": False,
        "nickname": "Mohi",
        "needs_reconnect": True,
    }
    assert alice.post("/api/v1/sync/nintendo").status_code == 409
    fake.token_status = 200
    assert connect(alice).status_code == 200
    assert nintendo_connection(alice)["needs_reconnect"] is False


def test_a_sync_before_connecting_is_refused(client):
    assert client.post("/api/v1/sync/nintendo").status_code == 409


def test_a_hidden_card_stays_hidden(client, factory, library):
    run(client, factory)
    with factory() as db:
        card = db.scalar(select(BoardCard).where(BoardCard.igdb_id == 11))
        card.hidden = True
        db.commit()
    run(client, factory)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(BoardCard).where(BoardCard.igdb_id == 11)) == 1
        assert db.scalar(select(BoardCard.hidden).where(BoardCard.igdb_id == 11)) is True


def test_an_image_link_outside_the_allowed_hosts_is_not_stored(client, factory, library):
    library.known[0]["imageUri"] = "https://evil.example/cover.jpg"
    run(client, factory)
    assert items(factory)[ANIMAL].image_url is None
    assert util.https_url("https://evil.example/cover.jpg") is None


def test_a_sync_in_one_item_steps_equals_an_unlimited_sync(client, factory, library):
    assert_steps_equal_one_run(factory, "nintendo", new_profile(client)[0], NintendoLibraryItem)
