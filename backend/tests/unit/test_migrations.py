"""Static migration checks that need no database. Drift against a live Postgres is
checked in tests/integration/test_migrations_pg.py."""

import io
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

import app.models  # noqa: F401
from app.db.base import Base

BACKEND = Path(__file__).resolve().parents[2]


def _config() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    return cfg


def test_single_head() -> None:
    assert len(ScriptDirectory.from_config(_config()).get_heads()) == 1


def test_offline_upgrade_creates_every_model_table(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost/x")
    get_settings.cache_clear()
    buf = io.StringIO()
    cfg = _config()
    cfg.output_buffer = buf
    with redirect_stdout(io.StringIO()):
        command.upgrade(cfg, "head", sql=True)
    get_settings.cache_clear()
    sql = buf.getvalue()
    for table in Base.metadata.tables:
        assert f"CREATE TABLE {table} " in sql, table
    for column in ("extractor_reason", "embedding_reason"):
        assert f"ALTER TABLE documents ADD COLUMN {column} " in sql
    assert "JSONB" in sql
    assert "uq_documents_tenant_uploader_checksum" in sql
