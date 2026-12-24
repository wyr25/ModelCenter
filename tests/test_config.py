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


def test_bailian_defaults():
    settings = Settings(secret_key="x" * 32, _env_file=None)
    assert settings.bailian_api_key == ""
    assert settings.bailian_base_url == (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )


def test_bailian_api_key_from_settings():
    settings = Settings(secret_key="x" * 32, bailian_api_key="sk-sp-test")
    assert settings.bailian_api_key == "sk-sp-test"
