from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRETS = {
    "",
    "dev-secret-change-me",
    "replace-with-a-random-32-byte-string",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ModelCenter"
    database_url: str = "sqlite:///./modelcenter.db"
    secret_key: str = "dev-secret-change-me"
    admin_email: str = "admin@modelcenter.local"
    admin_password: str = "admin123456"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    glm_api_key: str = ""
    glm_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    bailian_api_key: str = ""
    bailian_base_url: str = (
        "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )
    upstream_timeout_seconds: float = 60.0
    registration_credit_micros: int = 1_000_000
    cookie_secure: bool = False

    @field_validator("secret_key")
    @classmethod
    def _reject_insecure_secret(cls, value: str) -> str:
        if value.strip() in _INSECURE_SECRETS:
            raise ValueError(
                "SECRET_KEY must be a random value. Copy .env.example "
                "to .env and set a random SECRET_KEY."
            )
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
