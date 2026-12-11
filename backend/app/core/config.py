"""Application settings, loaded from environment variables (and an optional .env file).

Secrets use ``SecretStr`` so they are never rendered in reprs or logs.
"""

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    JSON = "json"
    CONSOLE = "console"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "document-ingestion-platform"
    environment: Environment = Environment.LOCAL
    api_prefix: str = "/api/v1"

    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.JSON

    database_url: SecretStr = Field(
        default=SecretStr("postgresql+psycopg://ingestion:ingestion@localhost:5432/ingestion"),
        description="SQLAlchemy URL. Contains credentials, hence SecretStr.",
    )
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_echo: bool = False
    database_connect_timeout_s: int = Field(default=3, ge=1, le=60)

    # Comma-separated origins allowed to call the API from a browser (the portal).
    cors_allowed_origins: str = "http://localhost:5173"

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
