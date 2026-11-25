from datetime import timedelta

import httpx
import pytest
from fakehttp import Router
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database
from app.database import Base
from app.integrations import _stored, save_credentials
from app.models import Profile, utcnow
from probes import gog_probe

ACCESS, REFRESH, USER = "acc-token-1111", "ref-token-2222", "5555555555"


@pytest.fixture
def profile(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", factory)
    with factory() as db:
        db.add(Profile(id=1, name="Alice", name_key="alice"))
        db.commit()
        yield db, factory


def store(db, expires_in):
    save_credentials(
        db, 1, "gog",
        {"access_token": ACCESS, "refresh_token": REFRESH, "user_id": USER,
         "access_expires_at": (utcnow() + expires_in).isoformat(), "username": "someone"},
    )  # fmt: skip


@pytest.fixture
def router(monkeypatch):
    r = Router(monkeypatch)
    r.on(
        "GET",
        "auth.gog.com/token",
        {"access_token": "new-acc-9999", "expires_in": 3600, "refresh_token": "new-ref-8888", "user_id": USER},
    )
    r.on("GET", "userData.json", {"username": "someone", "userId": USER})
    products = [
        {"id": 1, "title": "Game", "image": "//images.gog-statics.com/abc", "isGame": True, "isMovie": False},
        {"id": 2, "title": "A Soundtrack", "image": "//images.gog-statics.com/def", "isGame": False},
    ]
    r.on("GET", "getFilteredProducts", {"products": products, "totalPages": 1, "totalProducts": 2})
    r.on("HEAD", "images.gog-statics.com", httpx.Response(200, headers={"content-type": "image/jpeg"}))
    return r


def test_saved_tokens_are_used_without_refresh_and_nothing_leaks(profile, router, capsys, tmp_path):
    store(profile[0], timedelta(hours=1))
    assert gog_probe.main(["--profile", "Alice", "--save", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert not any("auth.gog.com" in url for _, url, _ in router.calls)
    for secret in (ACCESS, REFRESH, USER, "someone"):
        assert secret not in out
        assert all(secret not in p.read_text() for p in tmp_path.glob("*.json"))
    assert "FAIL" not in out and "totalProducts" in out
    assert "images.gog-statics.com" in out


def test_expired_token_is_refreshed_in_memory_only(profile, router, capsys):
    db, _ = profile
    store(db, timedelta(seconds=-5))
    before = dict(_stored(db, 1, "gog"))
    assert gog_probe.main(["--profile", "Alice", "--allow-refresh"]) == 0
    out = capsys.readouterr().out
    assert "NEW refresh token" in out
    assert "new-acc-9999" not in out and "new-ref-8888" not in out
    db.expire_all()
    assert _stored(db, 1, "gog") == before


def test_expired_token_is_not_refreshed_without_the_flag(profile, router, capsys):
    db, _ = profile
    store(db, timedelta(seconds=-5))
    assert gog_probe.main(["--profile", "Alice"]) == 0
    out = capsys.readouterr().out
    assert "not refreshing" in out and "GOG sync" in out and "--code" in out
    assert not any("auth.gog.com" in url for _, url, _ in router.calls)


@pytest.mark.parametrize("status", [500, 503, 401, 400])
def test_a_failed_refresh_is_never_sent_twice(profile, router, capsys, status):
    db, _ = profile
    store(db, timedelta(seconds=-5))
    router.routes = [r for r in router.routes if "auth.gog.com" not in r[1]]
    router.on("GET", "auth.gog.com/token", {"error": "invalid_grant"}, status=status)
    router.on("POST", "auth.gog.com/token", {"access_token": "x" * 12, "expires_in": 60, "refresh_token": "y" * 12})
    assert gog_probe.main(["--profile", "Alice", "--allow-refresh"]) == 1
    assert [m for m, url, _ in router.calls if "auth.gog.com" in url] == ["GET"]


def test_a_code_exchange_falls_back_to_post_only_when_the_method_is_rejected(router, capsys):
    router.routes = [r for r in router.routes if "auth.gog.com" not in r[1]]
    router.on("GET", "auth.gog.com/token", {"error": "server"}, status=503)
    router.on("POST", "auth.gog.com/token", {"access_token": "x" * 12, "expires_in": 60, "refresh_token": "y" * 12})
    assert gog_probe.main(["--code", "a" * 30]) == 1
    assert [m for m, url, _ in router.calls if "auth.gog.com" in url] == ["GET"]


def test_get_rejected_but_post_works_fails(profile, router, capsys):
    router.routes = [r for r in router.routes if "auth.gog.com" not in r[1]]
    router.on("GET", "auth.gog.com/token", {"error": "invalid_request"}, status=405)
    router.on("POST", "auth.gog.com/token", {"access_token": "x" * 12, "expires_in": 60, "refresh_token": "y" * 12})
    assert gog_probe.main(["--code", "a" * 30]) == 1
    assert "must use POST" in capsys.readouterr().out


def test_code_exchange_ok(router, capsys):
    assert gog_probe.main(["--code", "https://embed.gog.com/on_login_success?origin=client&code=" + "z" * 30]) == 0
    assert "GET with query parameters works" in capsys.readouterr().out


def test_partial_library_fails(profile, router, capsys):
    store(profile[0], timedelta(hours=1))
    router.routes = [r for r in router.routes if "getFilteredProducts" not in r[1]]
    router.on(
        "GET",
        "getFilteredProducts",
        {"products": [{"id": 1, "title": "G", "isGame": True}], "totalPages": 1, "totalProducts": 5},
    )
    assert gog_probe.main(["--profile", "Alice"]) == 1


def test_argument_errors(capsys):
    assert gog_probe.main([]) == 2
    assert gog_probe.main(["--profile", "x", "--code", "y"]) == 2
