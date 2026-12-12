import json
import logging

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import Settings
from app.main import create_app
from app.services.health import DependencyCheck


def _ok() -> None:
    return None


def _boom() -> None:
    raise ConnectionError("connection to db-host:5432 failed: password=hunter2")


def make_client(checks: list[DependencyCheck]) -> TestClient:
    app = create_app(Settings(), readiness_checks=checks)

    class Body(BaseModel):
        name: str
        count: int

    extra = APIRouter()

    @extra.get("/_test/crash")
    def crash() -> None:
        raise RuntimeError("secret internal detail /var/lib/data")

    @extra.post("/_test/validate")
    def validate(body: Body) -> Body:
        return body

    app.include_router(extra)
    return TestClient(app, raise_server_exceptions=False)


def test_liveness_ok() -> None:
    resp = make_client([]).get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readiness_all_ok() -> None:
    resp = make_client([DependencyCheck("database", _ok)]).get("/api/v1/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ready", "checks": {"database": "ok"}}


def test_readiness_failure_returns_503_without_details() -> None:
    client = make_client([DependencyCheck("database", _boom), DependencyCheck("queue", _ok)])
    resp = client.get("/api/v1/health/ready")
    assert resp.status_code == 503
    assert resp.json() == {"status": "not_ready", "checks": {"database": "failed", "queue": "ok"}}
    assert "hunter2" not in resp.text and "db-host" not in resp.text


def test_request_id_generated_and_returned() -> None:
    resp = make_client([]).get("/api/v1/health")
    rid = resp.headers["x-request-id"]
    assert len(rid) == 32


def test_safe_request_id_is_echoed() -> None:
    resp = make_client([]).get("/api/v1/health", headers={"X-Request-ID": "abc-12345678"})
    assert resp.headers["x-request-id"] == "abc-12345678"


@pytest.mark.parametrize(
    "bad", ["short", "has spaces in it!!", "x" * 65, "<script>alert(1)</script>"]
)
def test_unsafe_request_id_is_replaced(bad: str) -> None:
    resp = make_client([]).get("/api/v1/health", headers={"X-Request-ID": bad})
    assert resp.headers["x-request-id"] != bad


def test_unhandled_error_is_sanitized() -> None:
    resp = make_client([]).get("/_test/crash")
    assert resp.status_code == 500
    body = resp.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert body["error"]["request_id"] == resp.headers["x-request-id"]
    assert "secret" not in resp.text and "Traceback" not in resp.text


def test_validation_error_does_not_echo_input() -> None:
    resp = make_client([]).post("/_test/validate", json={"name": "SSN 123-45-6789", "count": "x"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "123-45-6789" not in resp.text


def test_unknown_route_uses_error_envelope() -> None:
    resp = make_client([]).get("/api/v1/nope")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_access_log_is_structured_and_correlated(capsys: pytest.CaptureFixture[str]) -> None:
    make_client([]).get("/api/v1/health?token=abc", headers={"X-Request-ID": "req-00000001"})
    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]
    access = [line for line in lines if line["logger"] == "app.access"]
    assert access, "expected an access log line"
    entry = access[-1]
    assert entry["request_id"] == "req-00000001"
    assert entry["path"] == "/api/v1/health"
    assert entry["status"] == 200
    assert "token=abc" not in json.dumps(entry)
    logging.getLogger().handlers.clear()


def test_unhandled_error_log_is_correlated(capsys: pytest.CaptureFixture[str]) -> None:
    resp = make_client([]).get("/_test/crash")
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.startswith("{")]
    errors = [x for x in lines if x["msg"] == "unhandled error"]
    assert errors and errors[-1]["request_id"] == resp.headers["x-request-id"]
    logging.getLogger().handlers.clear()
