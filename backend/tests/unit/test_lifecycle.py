"""State machine, runner and lifecycle endpoints."""

import itertools
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.time import utcnow
from app.models import AuditEvent, Document, IngestionJob, User
from app.models.enums import ProcessingStatus as S
from app.models.enums import UserRole
from app.services.ingestion.errors import ConfigurationError, PermanentError, TransientError
from app.services.ingestion.lifecycle import recover_stale_jobs
from app.services.ingestion.pipeline import PipelineContext, StageResult
from app.services.ingestion.runner import PipelineRunner, RunOutcome
from app.services.ingestion.stages.validate import ValidateStage
from app.services.ingestion.state_machine import (
    PROCESSING_STAGES,
    TRANSITIONS,
    InvalidTransitionError,
    transition,
)
from app.services.storage import LocalFileStorage
from tests.conftest import RecordingQueue

Factory = sessionmaker[Session]
LoginFn = Callable[[str], dict[str, str]]
SETTINGS = Settings(max_auto_retries=2, retry_backoff_base_s=10, retry_backoff_max_s=15)


class FakeStage:
    """A stage with scripted behaviour; everything around it is the real runner."""

    def __init__(self, status: S, action: Callable[[PipelineContext], Any] | None = None) -> None:
        self.status = status
        self.action = action
        self.runs = 0
        self.compensated = 0

    def run(self, ctx: PipelineContext) -> StageResult:
        self.runs += 1
        if self.action:
            self.action(ctx)
        return StageResult(metrics={"n": self.runs})

    def compensate(self, ctx: PipelineContext) -> None:
        self.compensated += 1


def stages(**actions: Callable[[PipelineContext], Any]) -> list[FakeStage]:
    return [FakeStage(s, actions.get(s.value)) for s in PROCESSING_STAGES]


def raising(exc: Exception) -> Callable[[PipelineContext], Any]:
    def _raise(_: PipelineContext) -> None:
        raise exc

    return _raise


@pytest.fixture
def alice(make_user: Callable[..., User], login: LoginFn) -> dict[str, str]:
    make_user("acme", "alice@acme.example")
    return login("alice@acme.example")


@pytest.fixture
def job_id(client: TestClient, alice: dict[str, str]) -> uuid.UUID:
    resp = client.post(
        "/api/v1/documents", headers=alice, files=[("files", ("a.txt", b"some text", "text/plain"))]
    )
    return uuid.UUID(resp.json()["results"][0]["job_id"])


@pytest.fixture
def run(session_factory: Factory, queue: RecordingQueue) -> Callable[..., RunOutcome]:
    def _run(job_id: uuid.UUID, stage_list: list[Any], **kw: Any) -> RunOutcome:
        runner = PipelineRunner(
            session_factory, queue, SETTINGS, stage_list, timeout_exceptions=(TimeoutError,)
        )
        return runner.run(job_id, **kw)

    return _run


def load(factory: Factory, job_id: uuid.UUID) -> tuple[IngestionJob, Document]:
    with factory() as s:
        job = s.get_one(IngestionJob, job_id)
        return job, s.get_one(Document, job.document_id)


# --- state machine -----------------------------------------------------------------


def test_every_transition_is_either_applied_or_rejected(
    session_factory: Factory, job_id: uuid.UUID
) -> None:
    for current, target in itertools.product(S, S):
        with session_factory() as s:
            job = s.get_one(IngestionJob, job_id)
            doc = s.get_one(Document, job.document_id)
            job.status = doc.status = current.value
            error = PermanentError("CORRUPT_FILE") if target == S.FAILED else None
            if target in TRANSITIONS[current]:
                transition(s, job, doc, target, error=error)
                assert job.status == doc.status == target.value
            else:
                with pytest.raises(InvalidTransitionError):
                    transition(s, job, doc, target, error=error)
                assert job.status == current.value
            s.rollback()


def test_completed_is_only_reachable_from_indexing() -> None:
    assert [s for s, targets in TRANSITIONS.items() if S.COMPLETED in targets] == [S.INDEXING]


# --- runner ------------------------------------------------------------------------


def test_upload_is_queued(queue: RecordingQueue, job_id: uuid.UUID) -> None:
    assert queue.jobs == [(job_id, 0)]


def test_successful_run_records_every_stage(
    run: Any, session_factory: Factory, job_id: uuid.UUID, client: TestClient, alice: dict[str, str]
) -> None:
    assert run(job_id, stages()) == RunOutcome.COMPLETED
    body = client.get(f"/api/v1/jobs/{job_id}", headers=alice).json()
    assert [s["status"] for s in body["stages"]] == [
        "uploaded",
        "queued",
        *[p.value for p in PROCESSING_STAGES],
        "completed",
    ]
    assert all(s["duration_ms"] is not None for s in body["stages"][:-1])
    assert body["stages"][2]["details"] == {"n": 1}
    assert body["started_at"].endswith("Z") and body["completed_at"]
    assert not body["can_retry"] and not body["can_cancel"]


def test_duplicate_delivery_is_skipped(run: Any, job_id: uuid.UUID) -> None:
    assert run(job_id, stages()) == RunOutcome.COMPLETED
    again = stages()
    assert run(job_id, again) == RunOutcome.SKIPPED
    assert run(uuid.uuid4(), again) == RunOutcome.SKIPPED
    assert again[0].runs == 0


def test_incomplete_pipeline_never_reports_completed(
    run: Any, session_factory: Factory, job_id: uuid.UUID
) -> None:
    assert run(job_id, stages()[:2]) == RunOutcome.FAILED
    assert load(session_factory, job_id)[0].error_code == "PIPELINE_INCOMPLETE"


def test_permanent_error_fails_without_retry(
    run: Any, session_factory: Factory, queue: RecordingQueue, job_id: uuid.UUID
) -> None:
    assert run(job_id, stages(extracting=raising(PermanentError("CORRUPT_FILE")))) == "failed"
    job, doc = load(session_factory, job_id)
    assert (doc.status, doc.error_code, doc.error_stage) == ("failed", "CORRUPT_FILE", "extracting")
    assert job.current_stage == "extracting" and not job.retryable
    assert len(queue.jobs) == 1


def test_transient_errors_retry_with_backoff_then_fail(
    run: Any, session_factory: Factory, queue: RecordingQueue, job_id: uuid.UUID
) -> None:
    def attempt() -> RunOutcome:
        return run(job_id, stages(embedding=raising(TransientError("STORAGE_UNAVAILABLE"))))

    assert [attempt(), attempt(), attempt()] == ["retrying", "retrying", "failed"]
    assert [delay for _, delay in queue.jobs] == [0, 10, 15]
    job, _ = load(session_factory, job_id)
    assert job.status == "failed" and job.retryable
    assert job.retry_count == 2 and job.attempt == 3


@pytest.mark.parametrize(
    "exc,code",
    [(TimeoutError(), "PROCESSING_TIMEOUT"), (ValueError("SECRET text"), "INTERNAL_ERROR")],
)
def test_unexpected_errors_are_sanitized(
    run: Any, session_factory: Factory, job_id: uuid.UUID, json_logs: Any, exc: Exception, code: str
) -> None:
    assert run(job_id, stages(chunking=raising(exc))) == RunOutcome.FAILED
    _, doc = load(session_factory, job_id)
    assert doc.error_code == code
    assert "SECRET" not in (doc.sanitized_error_message or "")
    assert "SECRET" not in str(json_logs())


def test_lost_worker_is_recovered_and_bounded(
    run: Any, session_factory: Factory, queue: RecordingQueue, job_id: uuid.UUID
) -> None:
    def crash(_: PipelineContext) -> None:
        raise KeyboardInterrupt  # process dies: nothing gets recorded

    for _ in range(3):
        with pytest.raises(KeyboardInterrupt):
            run(job_id, stages(extracting=crash))
        assert load(session_factory, job_id)[0].status == "extracting"
        assert run(job_id, stages()) == RunOutcome.SKIPPED  # plain duplicate: not touched
        run(job_id, stages(), redelivered=True)
    job, _ = load(session_factory, job_id)
    assert (job.status, job.error_code) == ("failed", "WORKER_LOST")
    assert len(queue.jobs) == 3


def test_cancel_during_run_abandons_and_cleans_up(
    run: Any, session_factory: Factory, job_id: uuid.UUID, client: TestClient, alice: dict[str, str]
) -> None:
    doc_id = load(session_factory, job_id)[1].id

    def cancel(_: PipelineContext) -> None:
        assert client.post(f"/api/v1/documents/{doc_id}/cancel", headers=alice).status_code == 200

    stage_list = stages(indexing=cancel)
    assert run(job_id, stage_list) == RunOutcome.ABANDONED
    assert load(session_factory, job_id)[0].status == "cancelled"
    assert stage_list[-1].compensated == 1


def test_superseded_attempt_cannot_overwrite_newer_one(
    run: Any, session_factory: Factory, job_id: uuid.UUID
) -> None:
    def supersede(_: PipelineContext) -> None:
        with session_factory() as s:
            job = s.get_one(IngestionJob, job_id)
            transition(s, job, s.get_one(Document, job.document_id), S.QUEUED)
            s.commit()

    stage_list = stages(chunking=supersede)
    assert run(job_id, stage_list) == RunOutcome.ABANDONED
    job, _ = load(session_factory, job_id)
    assert job.status == "queued" and job.attempt == 2
    assert stage_list[0].compensated == 0  # the newer attempt owns external data


# --- validate stage ----------------------------------------------------------------


def test_validate_stage_checks_stored_bytes(
    run: Any, session_factory: Factory, storage: LocalFileStorage, job_id: uuid.UUID, tmp_path: Path
) -> None:
    key = load(session_factory, job_id)[1].storage_key
    tampered = tmp_path / "t"
    tampered.write_bytes(b"tampered")
    storage.put_file(key, tampered, "text/plain")
    assert run(job_id, [ValidateStage(storage, SETTINGS), *stages()[1:]]) == RunOutcome.FAILED
    assert load(session_factory, job_id)[0].error_code == "CHECKSUM_MISMATCH"


def test_validate_stage_missing_object(
    run: Any, session_factory: Factory, storage: LocalFileStorage, job_id: uuid.UUID
) -> None:
    storage.delete(load(session_factory, job_id)[1].storage_key)
    assert run(job_id, [ValidateStage(storage, SETTINGS), *stages()[1:]]) == RunOutcome.FAILED
    assert load(session_factory, job_id)[0].error_code == "STORED_FILE_MISSING"


# --- endpoints ---------------------------------------------------------------------


def test_broker_down_marks_document_retryable(
    client: TestClient, alice: dict[str, str], queue: RecordingQueue
) -> None:
    queue.broken = True
    files = [("files", ("a.txt", b"some text", "text/plain"))]
    result = client.post("/api/v1/documents", headers=alice, files=files).json()["results"][0]
    assert result["outcome"] == "accepted" and result["status"] == "failed"
    queue.broken = False
    resp = client.post(f"/api/v1/documents/{result['document_id']}/retry", headers=alice)
    assert resp.status_code == 202 and resp.json()["status"] == "queued"
    assert resp.json()["error"] is None
    assert len(queue.jobs) == 1


def test_retry_rules(
    run: Any,
    client: TestClient,
    alice: dict[str, str],
    session_factory: Factory,
    job_id: uuid.UUID,
    db: Session,
) -> None:
    url = f"/api/v1/documents/{load(session_factory, job_id)[1].id}/retry"
    assert client.post(url, headers=alice).json()["error"]["code"] == "NOT_RETRYABLE"  # queued
    for _ in range(Settings().max_manual_retries):
        run(job_id, stages(extracting=raising(ConfigurationError("INTERNAL_ERROR"))))
        assert client.post(url, headers=alice).status_code == 202
    run(job_id, stages(extracting=raising(ConfigurationError("INTERNAL_ERROR"))))
    resp = client.post(url, headers=alice)
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "RETRY_LIMIT_REACHED")
    events = db.scalars(select(AuditEvent.event_type)).all()
    assert events.count("document.retry_requested") == Settings().max_manual_retries


def test_permanent_failure_cannot_be_retried(
    run: Any, client: TestClient, alice: dict[str, str], session_factory: Factory, job_id: uuid.UUID
) -> None:
    run(job_id, stages(extracting=raising(PermanentError("CORRUPT_FILE"))))
    doc_id = load(session_factory, job_id)[1].id
    resp = client.post(f"/api/v1/documents/{doc_id}/retry", headers=alice)
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "NOT_RETRYABLE")


def test_cancelled_job_is_not_processed_and_can_be_retried(
    run: Any, client: TestClient, alice: dict[str, str], session_factory: Factory, job_id: uuid.UUID
) -> None:
    doc_id = load(session_factory, job_id)[1].id
    assert client.post(f"/api/v1/documents/{doc_id}/cancel", headers=alice).json()["can_retry"]
    assert run(job_id, stages()) == RunOutcome.SKIPPED
    assert client.post(f"/api/v1/documents/{doc_id}/cancel", headers=alice).status_code == 409
    assert client.post(f"/api/v1/documents/{doc_id}/retry", headers=alice).status_code == 202
    assert run(job_id, stages()) == RunOutcome.COMPLETED


def test_other_tenants_and_users_get_404(
    client: TestClient,
    job_id: uuid.UUID,
    session_factory: Factory,
    make_user: Callable[..., User],
    login: LoginFn,
) -> None:
    doc_id = load(session_factory, job_id)[1].id
    make_user("globex", "eve@globex.example", UserRole.TENANT_ADMIN)
    make_user("acme", "bob@acme.example")
    for email in ("eve@globex.example", "bob@acme.example"):
        headers = login(email)
        assert client.get(f"/api/v1/jobs/{job_id}", headers=headers).status_code == 404
        for action in ("retry", "cancel"):
            resp = client.post(f"/api/v1/documents/{doc_id}/{action}", headers=headers)
            assert resp.status_code == 404
    assert load(session_factory, job_id)[0].status == "queued"


# --- stale job recovery ------------------------------------------------------------


@pytest.mark.parametrize("status,attempt", [("queued", 1), ("uploaded", 1), ("embedding", 2)])
def test_stale_jobs_are_republished(
    db: Session,
    queue: RecordingQueue,
    session_factory: Factory,
    job_id: uuid.UUID,
    status: str,
    attempt: int,
) -> None:
    queue.jobs.clear()
    assert recover_stale_jobs(db, queue, SETTINGS) == 0  # fresh: left alone
    old = utcnow() - timedelta(hours=2)
    db.execute(update(IngestionJob).values(status=status, updated_at=old))
    db.execute(update(Document).values(status=status))
    db.commit()
    assert recover_stale_jobs(db, queue, SETTINGS) == 1
    assert [j for j, _ in queue.jobs] == [job_id]
    job, _ = load(session_factory, job_id)
    assert job.status == "queued" and job.attempt == attempt
