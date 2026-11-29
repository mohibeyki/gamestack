"""GOG as a connected (not sign-in) account: the gog_accounts link, the 409 for a taken account, disconnect,
/api/auth/me connections, none mode, links made for older connections, and the migration."""

import sqlite3

import pytest
from sqlalchemy import func, select

from app import auth
from app.integrations import credentials_for, save_credentials
from app.models import GogAccount, IntegrationCredential
from tests.fakes import CODE, LOGIN_TOKEN
from tests.helpers import alembic, profile_of

TAKEN = "This GOG account is already connected to another Gamestack account"


@pytest.fixture
def fake(fake_gog):
    return fake_gog


def connect(client):
    return client.put("/api/v1/integrations/gog", json={"code": CODE})


def links(factory):
    with factory() as db:
        return db.scalars(select(GogAccount).order_by(GogAccount.id)).all()


def gog_connection(client):
    return client.get("/api/auth/me").json()["user"]["connections"]["gog"]


def test_connecting_links_the_account_and_me_lists_it(alice, factory, fake):
    assert alice.get("/api/auth/me").json()["user"]["connections"] == {"psn": None, "gog": None, "nintendo": None}
    assert connect(alice).json() == {"configured": True, "username": "galaxy_fan"}
    (link,) = links(factory)
    assert (link.gog_user_id, link.username) == (LOGIN_TOKEN, "galaxy_fan")
    gog = gog_connection(alice)
    assert gog["username"] == "galaxy_fan" and gog["linked_at"] and gog["needs_reconnect"] is False
    assert LOGIN_TOKEN not in alice.get("/api/auth/me").text


def test_gog_is_not_a_sign_in_method(alice):
    connect(alice)
    me = alice.get("/api/auth/me").json()["user"]
    assert set(me["providers"]) == set(auth.ACCOUNT_PROVIDERS) and "gog" not in me["providers"]
    assert alice.delete("/api/auth/gog").status_code == 404


def test_a_second_user_cannot_take_a_linked_gog_account(alice, bob, factory, fake):
    assert connect(alice).status_code == 200
    taken = connect(bob)
    assert taken.status_code == 409 and taken.json()["detail"] == TAKEN
    assert len(links(factory)) == 1
    with factory() as db:
        count = select(func.count()).select_from(IntegrationCredential).where(IntegrationCredential.platform == "gog")
        assert db.scalar(count) == 1
    assert bob.get("/api/auth/me").json()["user"]["connections"]["gog"] is None
    assert alice.delete("/api/v1/integrations/gog").status_code == 204
    assert connect(bob).status_code == 200


def test_reconnecting_with_another_gog_account_replaces_the_link(alice, factory, fake):
    connect(alice)
    connect(alice)
    assert len(links(factory)) == 1
    fake.user_id, fake.username = "7777", "second"
    assert connect(alice).json()["username"] == "second"
    (link,) = links(factory)
    assert (link.gog_user_id, link.username) == ("7777", "second")


def test_a_missing_gog_user_id_stores_nothing_for_an_account(alice, factory, fake):
    fake.user_id = None
    assert connect(alice).status_code == 502
    assert links(factory) == []
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(IntegrationCredential)) == 0


def test_disconnect_removes_credentials_and_link(alice, factory, fake):
    connect(alice)
    pid = profile_of(factory, alice)
    assert alice.delete("/api/v1/integrations/gog").status_code == 204
    assert links(factory) == []
    with factory() as db:
        assert credentials_for(db, pid, "gog") == {}
    assert gog_connection(alice) is None


def test_me_reports_an_expired_connection_and_a_legacy_one(alice, factory, fake):
    connect(alice)
    pid = profile_of(factory, alice)
    with factory() as db:
        save_credentials(db, pid, "gog", {**credentials_for(db, pid, "gog"), "needs_reconnect": True})
        db.query(GogAccount).delete()
        db.commit()
    gog = gog_connection(alice)
    assert gog == {"username": "galaxy_fan", "linked_at": None, "needs_reconnect": True}


def test_a_connection_without_a_link_is_linked_by_the_next_token_refresh(alice, factory, fake):
    connect(alice)
    pid = profile_of(factory, alice)
    with factory() as db:
        creds = credentials_for(db, pid, "gog")
        save_credentials(db, pid, "gog", {**creds, "access_expires_at": "2000-01-01T00:00:00+00:00"})
        db.query(GogAccount).delete()
        db.commit()
    assert alice.post("/api/v1/integrations/gog/test").status_code == 200
    (link,) = links(factory)
    assert (link.gog_user_id, link.username) == (LOGIN_TOKEN, "galaxy_fan")


def test_a_refresh_does_not_take_a_gog_account_another_user_holds(alice, bob, factory, fake):
    connect(alice)
    with factory() as db:
        pid = profile_of(factory, bob)
        save_credentials(db, pid, "gog", {"refresh_token": "r", "access_token": "a", "user_id": LOGIN_TOKEN,
                                          "access_expires_at": "2000-01-01T00:00:00+00:00"})  # fmt: skip
    assert bob.post("/api/v1/integrations/gog/test").status_code == 200  # still works, just not linked
    assert [link.user_id for link in links(factory)] == [links(factory)[0].user_id]
    assert gog_connection(bob)["linked_at"] is None


def test_deleting_the_account_removes_the_link(alice, factory, fake):
    connect(alice)
    name = alice.get("/api/auth/me").json()["user"]["display_name"]
    assert alice.request("DELETE", "/api/auth/me", json={"confirm": name}).status_code == 204
    assert links(factory) == []


def test_none_mode_connects_without_a_link(client, factory, fake):
    assert connect(client).json() == {"configured": True, "username": "galaxy_fan"}
    assert links(factory) == []
    assert client.get("/api/v1/integrations").json()["gog"]["configured"] is True
    assert client.delete("/api/v1/integrations/gog").status_code == 204
    assert client.get("/api/v1/integrations").json()["gog"]["configured"] is False


def test_the_migration_adds_the_table_to_a_populated_database(tmp_path):
    db_file = tmp_path / "pop.db"
    alembic(db_file, "upgrade", "0029_steam_no_achievements")
    with sqlite3.connect(db_file) as con:
        con.execute("INSERT INTO users (id, display_name, created_at) VALUES (1, 'Me', '2026-01-01')")
    alembic(db_file, "upgrade", "head")
    insert = "INSERT INTO gog_accounts (user_id, gog_user_id, username, linked_at) VALUES (?, ?, 'me', '2026-01-01')"
    with sqlite3.connect(db_file) as con:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute(insert, (1, "9"))
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(insert, (1, "8"))
        con.execute("DELETE FROM users WHERE id = 1")
        assert con.execute("SELECT COUNT(*) FROM gog_accounts").fetchone() == (0,)  # ON DELETE CASCADE
    alembic(db_file, "downgrade", "0029_steam_no_achievements")
    with sqlite3.connect(db_file) as con:
        assert con.execute("SELECT name FROM sqlite_master WHERE name='gog_accounts'").fetchall() == []
