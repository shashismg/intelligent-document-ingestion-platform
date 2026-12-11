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

    # --- Authentication (local development implementation, ADR-0005) ---
    # Required. Generate with: python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret_key: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "document-ingestion-platform"
    jwt_audience: str = "document-ingestion-portal"
    access_token_ttl_minutes: int = Field(default=30, ge=1, le=24 * 60)

    # Comma-separated origins allowed to call the API from a browser (the portal).
    cors_allowed_origins: str = "http://localhost:5173"

    def require_jwt_secret(self) -> str:
        """Return the signing key, refusing to run with a missing or weak one."""
        if self.jwt_secret_key is None:
            raise RuntimeError("JWT_SECRET_KEY is not set")
        secret = self.jwt_secret_key.get_secret_value()
        if len(secret) < 32:
            raise RuntimeError("JWT_SECRET_KEY must be at least 32 characters")
        if self.environment == Environment.PRODUCTION and secret.startswith("change-me"):
            raise RuntimeError("JWT_SECRET_KEY still has the placeholder value")
        return secret

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
