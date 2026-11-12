import pytest

from app.config import Settings


def test_rejects_default_secret_key():
    with pytest.raises(ValueError):
        Settings(secret_key="dev-secret-change-me")


def test_rejects_placeholder_secret_key():
    with pytest.raises(ValueError):
        Settings(secret_key="replace-with-a-random-32-byte-string")


def test_accepts_custom_secret_key():
    settings = Settings(secret_key="x" * 32)
    assert settings.secret_key == "x" * 32
