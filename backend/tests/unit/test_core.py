import json
import logging

import pytest

from app.core.config import Settings
from app.core.context import get_log_context, log_context
from app.core.logging import JsonFormatter


def test_database_url_is_secret() -> None:
    s = Settings(database_url="postgresql+psycopg://u:topsecret@h/db")  # type: ignore[arg-type]
    assert "topsecret" not in repr(s)
    assert "topsecret" not in str(s.model_dump())


def test_cors_origins_parsing() -> None:
    s = Settings(cors_allowed_origins=" http://a:1 , ,http://b ")
    assert s.cors_origins == ["http://a:1", "http://b"]


def test_log_context_nests_and_restores() -> None:
    with log_context(request_id="r1", tenant_id="t1"):
        with log_context(document_id="d1"):
            assert get_log_context() == {"request_id": "r1", "tenant_id": "t1", "document_id": "d1"}
        assert "document_id" not in get_log_context()
    assert get_log_context() == {}


def test_log_context_rejects_unknown_keys() -> None:
    with pytest.raises(ValueError, match="unsupported"), log_context(document_text="oops"):
        pass


def test_json_formatter_includes_context_and_fields() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "stage done", (), None)
    record.fields = {"duration_ms": 12, "chunks": 3}
    with log_context(job_id="j1"):
        out = json.loads(JsonFormatter().format(record))
    assert out["msg"] == "stage done"
    assert out["job_id"] == "j1"
    assert out["duration_ms"] == 12 and out["chunks"] == 3
    assert out["level"] == "INFO"


def test_vendor_telemetry_is_switched_off() -> None:
    import os

    import app  # noqa: F401

    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1"
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
