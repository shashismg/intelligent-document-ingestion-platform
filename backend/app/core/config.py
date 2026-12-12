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


class StorageBackend(StrEnum):
    LOCAL = "local"  # filesystem directory; development and tests
    S3 = "s3"  # S3-compatible (SeaweedFS locally, S3 in production)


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

    # --- Object storage (private; keys are generated, never derived from filenames) ---
    storage_backend: StorageBackend = StorageBackend.LOCAL
    local_storage_path: str = ".data/objects"
    s3_endpoint_url: str | None = None  # e.g. http://object-storage:8333; None = AWS default
    s3_region: str = "us-east-1"
    s3_bucket: str = "ingestion-originals"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_server_side_encryption: str | None = None  # e.g. AES256 or aws:kms

    # --- Upload limits ---
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, ge=1)
    max_files_per_upload: int = Field(default=10, ge=1, le=100)
    # Guards applied before opening any ZIP-based (OOXML) file.
    zip_max_entries: int = Field(default=10_000, ge=1)
    zip_max_uncompressed_bytes: int = Field(default=250 * 1024 * 1024, ge=1)
    zip_max_compression_ratio: int = Field(default=100, ge=1)

    # --- Extraction ---
    max_pdf_pages: int = Field(default=500, ge=1)
    max_ocr_pages: int = Field(default=50, ge=0)
    max_table_cells: int = Field(default=200_000, ge=1)
    max_text_chars: int = Field(default=10_000_000, ge=1)
    xlsx_include_hidden_sheets: bool = False
    docling_artifacts_path: str | None = None  # None = Docling's own download cache
    docling_num_threads: int = Field(default=4, ge=1)
    ocr_enabled: bool = True
    ocr_languages: str = "eng"  # comma-separated Tesseract codes, e.g. "eng,deu"
    tessdata_path: str | None = None  # None = TESSDATA_PREFIX
    # A page with an image and fewer text characters than this is treated as scanned.
    ocr_min_chars_per_page: int = Field(default=25, ge=0)
    ocr_low_confidence: float = Field(default=0.6, ge=0, le=1)

    # --- Analysis and chunking (sizes in tokens of the embedding model) ---
    chunk_target_tokens: int = Field(default=400, ge=20)
    chunk_overlap_tokens: int = Field(default=50, ge=0)
    max_chunks_per_document: int = Field(default=20_000, ge=1)
    # Per-format policy chosen by an administrator, e.g. "pdf=section,docx=recursive_text"
    chunking_policy_overrides: str = ""
    # Integration point only: no classifier is shipped, and the rules decide without one.
    policy_classifier_enabled: bool = False

    # --- Embeddings (local model by default; no data leaves the machine) ---
    embedding_provider: str = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_cache_path: str | None = None  # None = the library's own cache directory
    embedding_batch_size: int = Field(default=32, ge=1, le=1024)
    embedding_threads: int | None = Field(default=None, ge=1)  # None = all cores

    # --- Vector store ---
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_timeout_s: int = Field(default=30, ge=1)
    qdrant_collection_prefix: str = "chunks"

    # --- Job queue and worker ---
    broker_url: SecretStr = SecretStr("redis://localhost:6379/0")
    broker_filesystem_dir: str = ".data/broker"  # only for filesystem:// (tests)
    task_soft_time_limit_s: int = Field(default=300, ge=1)
    task_hard_time_limit_s: int = Field(default=360, ge=2)
    worker_max_tasks_per_child: int = Field(default=50, ge=1)
    worker_max_memory_per_child_kb: int = Field(default=4_000_000, ge=100_000)
    max_auto_retries: int = Field(default=3, ge=0, le=10)
    max_manual_retries: int = Field(default=5, ge=0, le=50)
    retry_backoff_base_s: float = Field(default=5, ge=0)
    retry_backoff_max_s: float = Field(default=120, ge=0)
    stale_queued_after_s: int = Field(default=900, ge=1)
    recovery_interval_s: int = Field(default=300, ge=1)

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
    def ocr_language_list(self) -> list[str]:
        return [x.strip() for x in self.ocr_languages.split(",") if x.strip()]

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
