from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    graph_api_version: str = "v25.0"
    meta_app_id: str = ""
    meta_app_secret: str
    meta_verify_token: str
    meta_business_id: str | None = None
    system_user_access_token: str

    telegram_bot_token: str
    telegram_admin_ids: list[int] = Field(default_factory=list)
    telegram_webhook_secret: str = ""

    database_path: str = "data/fp_comment_bot.sqlite3"
    agent_default_running: bool = False
    deletion_mode: Literal["hide", "delete"] = "hide"
    default_language: str = "en"
    meta_process_organic_comments: bool = True

    request_timeout_seconds: float = 20.0

    @field_validator("telegram_admin_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return [int(item) for item in value]
        if isinstance(value, str):
            return [int(part.strip()) for part in value.split(",") if part.strip()]
        return [int(value)]


@lru_cache
def get_settings() -> Settings:
    return Settings()
