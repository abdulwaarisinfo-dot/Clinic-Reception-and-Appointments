"""Application settings, loaded from environment / .env. No secrets are hardcoded."""
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    MONGO_URI: str = "mongodb://localhost:27017"
    DB_NAME: str = "dental_clinic"
    TIMEZONE: str = "Asia/Karachi"
    # live: the real MongoDB in MONGO_URI. sample: an in-memory clinic built at startup; MongoDB is never contacted.
    DATA_SOURCE: Literal["live", "sample"] = "live"

    # Secrets: deliberately no defaults, the app refuses to start without them.
    SECRET_KEY: str
    ADMIN_EMAIL: str
    ADMIN_PASSWORD: str
    API_KEY: str

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.TIMEZONE)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
