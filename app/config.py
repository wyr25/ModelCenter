from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    upstream_timeout_seconds: float = 60.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
