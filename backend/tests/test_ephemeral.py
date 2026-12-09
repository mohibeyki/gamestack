from sqlalchemy import text

from app import auth, ephemeral
from app.database import SessionLocal
from tests.helpers import expire_ephemeral_state


def stored_rows():
    with SessionLocal() as db:
        return db.execute(text("SELECT key, value FROM ephemeral_state")).all()


def test_a_value_is_taken_once():
    ephemeral.put("kind:a", {"n": 1}, 60)
    assert ephemeral.take("kind:a") == {"n": 1}
    assert ephemeral.take("kind:a") is None


def test_an_expired_value_is_not_returned_and_purge_removes_it():
    ephemeral.put("kind:a", "x", 60)
    expire_ephemeral_state()
    assert ephemeral.peek("kind:a") is None
    ephemeral.purge()
    assert stored_rows() == []


def test_put_replaces_the_old_value():
    ephemeral.put("kind:a", "old", 60)
    ephemeral.put("kind:a", "new", 60)
    assert ephemeral.take("kind:a") == "new"


def test_add_once_refuses_a_second_use_until_expiry():
    assert ephemeral.add_once("nonce:a", 60) is True
    assert ephemeral.add_once("nonce:a", 60) is False
    expire_ephemeral_state()
    assert ephemeral.add_once("nonce:a", 60) is True


def test_a_code_redeemed_with_the_wrong_kind_is_used_up():
    code = auth._issue("login", 1)
    assert auth._redeem(code, "link") is None
    assert auth._redeem(code, "login") is None


def test_no_plaintext_code_or_secret_is_stored():
    code = auth._issue("link_result", 1, auth.Identity("xbox", "1", "n", None, {"refresh": "SECRET-TOKEN"}))
    auth._start("state-value", "discord", "verifier-value")
    dump = " ".join(f"{key} {value}" for key, value in stored_rows())
    for secret in (code, "state-value", "verifier-value", "SECRET-TOKEN"):
        assert secret not in dump
    assert auth._redeem(code, "link_result").ident.credentials == {"refresh": "SECRET-TOKEN"}
