import asyncio

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from app import main, security
from app.config import Settings, get_settings
from app.models import IntegrationCredential, Profile


def _startup():
    async def run():
        async with main.lifespan(main.app):
            pass

    asyncio.run(run())


VALID_KEY = Fernet.generate_key().decode()


@pytest.mark.parametrize(
    "key", ["", "   ", "not-a-fernet-key", f"{VALID_KEY},oops"], ids=["empty", "blank", "not-a-key", "key-then-garbage"]
)
def test_startup_fails_without_a_usable_encryption_key(settings_env, key):
    settings_env(app_encryption_key=key)
    with pytest.raises(security.CredentialError, match="APP_ENCRYPTION_KEY"):
        _startup()


def test_startup_succeeds_with_a_key_list(settings_env, factory, monkeypatch):
    monkeypatch.setattr(main, "SessionLocal", factory)
    settings_env(app_encryption_key=f"{Fernet.generate_key().decode()}, {Fernet.generate_key().decode()}")
    _startup()


@pytest.mark.parametrize("value", ["*", "https://a.example,*", "https://*.example.com"])
def test_cors_wildcard_is_rejected_with_a_clear_error(value):
    with pytest.raises(ValidationError, match=r"CORS_ORIGINS must list exact origins"):
        Settings(cors_origins=value)


def test_cors_exact_origins_are_fine():
    assert Settings(cors_origins="https://a.example,https://b.example").cors_origins


def test_old_keys_still_decrypt_and_the_first_key_encrypts(settings_env):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings_env(app_encryption_key=old)
    token = security.encrypt_secret("hunter2")
    settings_env(app_encryption_key=f"{new},{old}")
    assert security.decrypt_secret(token) == "hunter2"
    fresh = security.encrypt_secret("fresh")
    settings_env(app_encryption_key=new)
    assert security.decrypt_secret(fresh) == "fresh"
    with pytest.raises(security.CredentialError):
        security.decrypt_secret(token)


def test_rotate_key_reencrypts_with_the_first_key(settings_env, factory, monkeypatch):
    from app import rotate_key

    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings_env(app_encryption_key=old)
    with factory() as db:
        profile = Profile()
        db.add(profile)
        db.flush()
        profile_id = profile.id
        db.add(
            IntegrationCredential(
                profile_id=profile_id, platform="steam", encrypted_payload=security.encrypt_secret("{}")
            )
        )
        db.commit()
    monkeypatch.setattr(rotate_key, "SessionLocal", factory)
    settings_env(app_encryption_key=f"{new},{old}")
    assert rotate_key.rotate() == 1
    settings_env(app_encryption_key=new)
    with factory() as db:
        assert security.decrypt_secret(db.get(IntegrationCredential, (profile_id, "steam")).encrypted_payload) == "{}"
    assert get_settings().app_encryption_key == new
