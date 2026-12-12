"""The only place where job and document status changes.

Every change is checked against the transition table, mirrored to the document, and
recorded as a stage event. Leaving a stage also records how long it took.
"""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time import as_utc, utcnow
from app.models import Document, IngestionJob, JobStageEvent
from app.models.enums import TERMINAL_STATUSES, ProcessingStatus
from app.services.ingestion.errors import ProcessingError

logger = logging.getLogger(__name__)

S = ProcessingStatus

PROCESSING_STAGES: tuple[ProcessingStatus, ...] = (
    S.VALIDATING,
    S.EXTRACTING,
    S.ANALYZING,
    S.CHUNKING,
    S.EMBEDDING,
    S.INDEXING,
)


def _build_table() -> dict[ProcessingStatus, frozenset[ProcessingStatus]]:
    table: dict[ProcessingStatus, set[ProcessingStatus]] = {
        S.UPLOADED: {S.QUEUED, S.FAILED, S.CANCELLED},
        S.QUEUED: {S.VALIDATING, S.FAILED, S.CANCELLED},
        S.COMPLETED: set(),
        S.FAILED: {S.QUEUED},
        S.CANCELLED: {S.QUEUED},
    }
    for i, stage in enumerate(PROCESSING_STAGES):
        following = PROCESSING_STAGES[i + 1] if i + 1 < len(PROCESSING_STAGES) else S.COMPLETED
        # -> QUEUED: automatic retry or recovery after a lost worker.
        table[stage] = {following, S.FAILED, S.QUEUED, S.CANCELLED}
    return {k: frozenset(v) for k, v in table.items()}


TRANSITIONS = _build_table()


class InvalidTransitionError(Exception):
    def __init__(self, current: ProcessingStatus, target: ProcessingStatus) -> None:
        super().__init__(f"invalid transition {current.value} -> {target.value}")


def can_transition(current: ProcessingStatus, target: ProcessingStatus) -> bool:
    return target in TRANSITIONS[current]


def transition(
    session: Session,
    job: IngestionJob,
    document: Document,
    target: ProcessingStatus,
    *,
    stage_details: dict[str, Any] | None = None,
    reason: str | None = None,
    error: ProcessingError | None = None,
) -> None:
    """Move the job to ``target``. The caller commits.

    ``stage_details`` are safe metrics about the stage being left. ``error`` is required
    for FAILED. Entering QUEUED from anything but UPLOADED starts a new attempt, which
    also invalidates any worker still running the previous one.
    """
    current = ProcessingStatus(job.status)
    if not can_transition(current, target):
        logger.error(
            "invalid transition rejected",
            extra={"fields": {"from_status": current.value, "to_status": target.value}},
        )
        raise InvalidTransitionError(current, target)
    if target == S.FAILED and error is None:
        raise ValueError("a failure needs an error")

    now = utcnow()
    last = session.scalar(
        select(JobStageEvent)
        .where(JobStageEvent.job_id == job.id, JobStageEvent.tenant_id == job.tenant_id)
        .order_by(JobStageEvent.id.desc())
        .limit(1)
    )
    duration_ms: int | None = None
    if last is not None:
        duration_ms = max(0, int((now - as_utc(last.occurred_at)).total_seconds() * 1000))
        last.duration_ms = duration_ms
        if stage_details:
            last.details = {**(last.details or {}), **stage_details}

    if target == S.QUEUED:
        if current != S.UPLOADED:
            job.attempt += 1
        job.started_at = None
        job.completed_at = None
    if target == S.VALIDATING:
        job.started_at = now
    if target in TERMINAL_STATUSES:
        job.completed_at = now

    if target == S.FAILED and error is not None:
        job.error_code = document.error_code = error.code
        job.error_stage = document.error_stage = current.value
        job.sanitized_error_message = document.sanitized_error_message = error.user_message[:500]
        job.retryable = error.user_retryable
    else:
        job.error_code = document.error_code = None
        job.error_stage = document.error_stage = None
        job.sanitized_error_message = document.sanitized_error_message = None
        job.retryable = False

    job.status = document.status = target.value
    # On failure current_stage keeps naming the stage that failed.
    if target != S.FAILED:
        job.current_stage = target.value
    job.updated_at = document.updated_at = now

    details: dict[str, Any] = {}
    if reason:
        details["reason"] = reason
    if error:
        details["error_code"] = error.code
    session.add(
        JobStageEvent(
            tenant_id=job.tenant_id,
            job_id=job.id,
            attempt=job.attempt,
            from_status=current.value,
            to_status=target.value,
            occurred_at=now,
            details=details or None,
        )
    )
    session.flush()
    logger.info(
        "job transition",
        extra={
            "fields": {
                "from_status": current.value,
                "to_status": target.value,
                "attempt": job.attempt,
                "duration_ms": duration_ms,
                **details,
            }
        },
    )
