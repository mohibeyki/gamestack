"""PlayStation as a connected (not sign-in) account: the psn_accounts link, the 409 for a taken account,
disconnect, /api/auth/me connections, none mode, the migration and auto-sync skipping an expired connection."""

import sqlite3
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import auth, main
from app.config import get_settings
from app.integrations import credentials_for, save_credentials
from app.models import IntegrationCredential, PsnAccount, SyncRun
from tests.fakes import NPSSO
from tests.helpers import alembic, profile_of

TAKEN = "This PlayStation account is already connected to another Gamestack account"


@pytest.fixture
def fake(fake_psn):
    return fake_psn


def connect(client):
    return client.put("/api/v1/integrations/psn", json={"npsso": NPSSO})


def links(factory):
    with factory() as db:
        return db.scalars(select(PsnAccount).order_by(PsnAccount.id)).all()


def test_connecting_links_the_account_with_its_avatar(alice, factory, fake):
    assert alice.get("/api/auth/me").json()["user"]["connections"] == {"psn": None, "gog": None, "nintendo": None}
    assert connect(alice).json() == {"configured": True, "online_id": "PlayerOne"}
    (link,) = links(factory)
    assert (link.psn_account_id, link.online_id) == (fake.account_id, "PlayerOne")
    assert link.avatar_url == "https://image.api.playstation.com/avatar/xl.png"  # the largest size
    psn = alice.get("/api/auth/me").json()["user"]["connections"]["psn"]
    assert psn["online_id"] == "PlayerOne" and psn["avatar_url"] == link.avatar_url
    assert psn["linked_at"] and psn["expires_at"] and psn["needs_reconnect"] is False


def test_psn_is_not_a_sign_in_method(alice):
    connect(alice)
    me = alice.get("/api/auth/me").json()["user"]
    assert set(me["providers"]) == set(auth.ACCOUNT_PROVIDERS) and "psn" not in me["providers"]
    assert alice.delete("/api/auth/psn").status_code == 404
    with pytest.raises(ValueError):
        auth.parse_account_ref("psn:1111111111111111111")


def test_an_avatar_off_the_image_allowlist_is_dropped(alice, factory, fake):
    fake.avatar = "https://evil.example.com/a.png"
    fake.account_id = "2222222222222222222"
    connect(alice)
    # the small one is on an allowed host, so it is the one kept
    assert links(factory)[0].avatar_url == "https://image.api.playstation.com/avatar/s.png"


def test_a_second_user_cannot_take_a_linked_psn_account(alice, bob, factory, fake):
    assert connect(alice).status_code == 200
    taken = connect(bob)
    assert taken.status_code == 409 and taken.json()["detail"] == TAKEN
    assert len(links(factory)) == 1
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(IntegrationCredential).where(
            IntegrationCredential.platform == "psn")) == 1  # fmt: skip
    assert bob.get("/api/auth/me").json()["user"]["connections"] == {"psn": None, "gog": None, "nintendo": None}
    # Once the first user disconnects, the account is free again.
    assert alice.delete("/api/v1/integrations/psn").status_code == 204
    assert connect(bob).status_code == 200


def test_reconnecting_with_another_psn_account_replaces_the_link(alice, factory, fake):
    connect(alice)
    first = links(factory)[0].linked_at
    fake.account_id, fake.online_id = "3333333333333333333", "PlayerTwo"
    assert connect(alice).json()["online_id"] == "PlayerTwo"
    (link,) = links(factory)
    assert (link.psn_account_id, link.online_id) == ("3333333333333333333", "PlayerTwo")
    assert link.linked_at >= first


def test_reconnecting_the_same_account_keeps_one_row(alice, factory, fake):
    connect(alice)
    connect(alice)
    assert len(links(factory)) == 1


def test_disconnect_removes_credentials_and_link(alice, factory, fake):
    connect(alice)
    pid = profile_of(factory, alice)
    assert alice.delete("/api/v1/integrations/psn").status_code == 204
    assert links(factory) == []
    with factory() as db:
        assert credentials_for(db, pid, "psn") == {}
    assert alice.get("/api/auth/me").json()["user"]["connections"] == {"psn": None, "gog": None, "nintendo": None}


def test_a_profile_read_failure_stores_nothing_for_an_account(alice, factory, fake):
    fake.account_id = None
    response = connect(alice)
    assert response.status_code == 502
    assert links(factory) == []
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(IntegrationCredential)) == 0


def test_me_reports_an_expired_connection_and_a_legacy_one(alice, factory, fake):
    connect(alice)
    pid = profile_of(factory, alice)
    with factory() as db:
        creds = credentials_for(db, pid, "psn")
        save_credentials(db, pid, "psn", {**creds, "needs_reconnect": True})
    psn = alice.get("/api/auth/me").json()["user"]["connections"]["psn"]
    assert psn["needs_reconnect"] is True and psn["expires_at"] is None and psn["online_id"] == "PlayerOne"
    with factory() as db:  # connected before links existed: no row, but the sign-in is stored
        db.query(PsnAccount).delete()
        db.commit()
    legacy = alice.get("/api/auth/me").json()["user"]["connections"]["psn"]
    assert legacy["online_id"] == "PlayerOne" and legacy["avatar_url"] is None and legacy["linked_at"] is None


def test_deleting_the_account_removes_the_link(alice, factory, fake):
    connect(alice)
    name = alice.get("/api/auth/me").json()["user"]["display_name"]
    assert alice.request("DELETE", "/api/auth/me", json={"confirm": name}).status_code == 204
    assert links(factory) == []


def test_none_mode_connects_without_a_link(client, factory, fake):
    assert connect(client).json() == {"configured": True, "online_id": "PlayerOne"}
    assert links(factory) == []
    assert client.get("/api/v1/integrations").json()["psn"]["configured"] is True
    assert client.delete("/api/v1/integrations/psn").status_code == 204
    assert client.get("/api/v1/integrations").json()["psn"]["configured"] is False


def test_the_migration_adds_the_table_to_a_populated_database(tmp_path):
    db_file = tmp_path / "pop.db"
    alembic(db_file, "upgrade", "0025_playing_status")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO users (id, display_name, created_at) VALUES (1, 'Me', '2026-01-01')")
        con.execute(
            "INSERT INTO discord_accounts (user_id, discord_id, username, linked_at) VALUES (1,'5','me','2026-01-01')"
        )
    alembic(db_file, "upgrade", "head")
    with sqlite3.connect(db_file) as con:
        con.execute("PRAGMA foreign_keys=ON")
        assert con.execute("SELECT COUNT(*) FROM discord_accounts").fetchone() == (1,)
        con.execute(
            "INSERT INTO psn_accounts (user_id, psn_account_id, online_id, linked_at) VALUES (1,'9','Me','2026-01-01')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO psn_accounts (user_id, psn_account_id, online_id, linked_at) VALUES (1,'8','x','y')"
            )
        con.execute("DELETE FROM users WHERE id = 1")
        assert con.execute("SELECT COUNT(*) FROM psn_accounts").fetchone() == (0,)  # ON DELETE CASCADE
    alembic(db_file, "downgrade", "0025_playing_status")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT name FROM sqlite_master WHERE name='psn_accounts'").fetchall() == []


def test_auto_sync_skips_an_expired_playstation_connection(factory, monkeypatch):
    from fastapi.testclient import TestClient

    from app.board import create_profile
    from app.database import get_db

    queued = []
    monkeypatch.setattr(main, "_run_sync_task", queued.append)
    monkeypatch.setenv("AUTO_SYNC_HOURS", "24")
    monkeypatch.setenv("IGDB_CLIENT_ID", "id")
    monkeypatch.setenv("IGDB_CLIENT_SECRET", "secret")
    get_settings.cache_clear()
    main._auto_sync_checked.clear()

    def override():
        with factory() as db:
            yield db

    main.app.dependency_overrides[get_db] = override
    now = main.utcnow()
    live = {
        "refresh_token": "r",
        "access_token": "a",
        "refresh_expires_at": (now + timedelta(days=30)).isoformat(),
    }
    with factory() as db:
        pid = create_profile(db, None).id
        db.commit()
        save_credentials(db, pid, "psn", {**live, "needs_reconnect": True})
    try:
        with TestClient(main.app, base_url="http://localhost") as c:
            c.get("/api/v1/board")
            assert queued == []  # rejected by Sony: needs a new NPSSO
            for creds in ({**live, "refresh_expires_at": (now - timedelta(days=1)).isoformat()}, live):
                with factory() as db:
                    save_credentials(db, pid, "psn", creds)
                main._auto_sync_checked.clear()
                c.get("/api/v1/board")
                if creds is live:
                    break
                assert queued == []  # refresh token ran out
    finally:
        main.app.dependency_overrides.clear()
        get_settings.cache_clear()
    with factory() as db:
        assert [r.platform for r in db.scalars(select(SyncRun))] == ["psn"]  # only the valid one
