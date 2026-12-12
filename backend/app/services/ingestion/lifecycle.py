"""Operations that move jobs in and out of the queue: submit, retry, cancel, recover."""

import logging
import uuid
from datetime import timedelta

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.context import log_context
from app.core.errors import ConflictError
from app.core.time import utcnow
from app.models import Document, IngestionJob
from app.models.enums import ProcessingStatus
from app.services.audit import record_audit
from app.services.auth.principal import Principal
from app.services.ingestion.documents import get_document
from app.services.ingestion.errors import TransientError
from app.services.ingestion.queue import JobQueue, QueueError
from app.services.ingestion.state_machine import PROCESSING_STAGES, can_transition, transition

logger = logging.getLogger(__name__)


def lock_job(session: Session, job_id: uuid.UUID) -> tuple[IngestionJob, Document] | None:
    """Load a job and its document, locking the job row until the transaction ends."""
    job = session.scalar(
        select(IngestionJob)
        .where(IngestionJob.id == job_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if job is None:
        return None
    doc = session.scalar(
        select(Document)
        .where(Document.id == job.document_id, Document.tenant_id == job.tenant_id)
        .execution_options(populate_existing=True)
    )
    return (job, doc) if doc is not None else None


def submit(
    session: Session,
    queue: JobQueue,
    job: IngestionJob,
    document: Document,
    *,
    reason: str | None = None,
    delay_seconds: float = 0,
) -> bool:
    """Commit QUEUED, then publish. Returns False if the broker refused the job.

    Committing first means a worker can never receive a job it cannot see. If the process
    dies in between, ``recover_stale_jobs`` publishes it again.
    """
    transition(session, job, document, ProcessingStatus.QUEUED, reason=reason)
    session.commit()
    try:
        queue.enqueue(job.id, delay_seconds=delay_seconds)
        return True
    except QueueError:
        logger.exception("enqueue failed")
        transition(
            session,
            job,
            document,
            ProcessingStatus.FAILED,
            error=TransientError("QUEUE_UNAVAILABLE"),
        )
        session.commit()
        return False


def _locked_for(
    session: Session, principal: Principal, document_id: uuid.UUID
) -> tuple[IngestionJob, Document]:
    doc = get_document(session, principal, document_id)  # tenant + visibility check
    job_id = session.scalar(
        select(IngestionJob.id).where(
            IngestionJob.document_id == doc.id, IngestionJob.tenant_id == principal.tenant_id
        )
    )
    locked = lock_job(session, job_id) if job_id else None
    if locked is None:
        raise ConflictError("This document has no processing job.", code="NO_JOB")
    return locked


def retry_document(
    session: Session,
    queue: JobQueue,
    settings: Settings,
    principal: Principal,
    document_id: uuid.UUID,
) -> IngestionJob:
    job, doc = _locked_for(session, principal, document_id)
    if job.status == ProcessingStatus.FAILED and not job.retryable:
        raise ConflictError(
            "This failure cannot be fixed by retrying. Correct the file and upload it again.",
            code="NOT_RETRYABLE",
        )
    if job.status not in (ProcessingStatus.FAILED, ProcessingStatus.CANCELLED):
        raise ConflictError(
            "Only failed or cancelled documents can be retried.", code="NOT_RETRYABLE"
        )
    if job.manual_retry_count >= settings.max_manual_retries:
        raise ConflictError(
            f"The limit of {settings.max_manual_retries} retries has been reached.",
            code="RETRY_LIMIT_REACHED",
        )
    job.manual_retry_count += 1
    job.retry_count = 0  # a fresh budget of automatic retries
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        event_type="document.retry_requested",
        document_id=doc.id,
        job_id=job.id,
        details={"manual_retry_count": job.manual_retry_count},
    )
    submit(session, queue, job, doc, reason="manual_retry")
    return job


def cancel_document(session: Session, principal: Principal, document_id: uuid.UUID) -> IngestionJob:
    """Stop processing. A running worker notices at its next stage change."""
    job, doc = _locked_for(session, principal, document_id)
    if not can_transition(ProcessingStatus(job.status), ProcessingStatus.CANCELLED):
        raise ConflictError("This document is not being processed.", code="NOT_CANCELLABLE")
    transition(session, job, doc, ProcessingStatus.CANCELLED, reason="cancelled_by_user")
    record_audit(
        session,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user_id,
        event_type="document.cancelled",
        document_id=doc.id,
        job_id=job.id,
    )
    session.commit()
    return job


def recover_stale_jobs(session: Session, queue: JobQueue, settings: Settings) -> int:
    """Re-publish jobs whose message or worker was lost. Safe to run repeatedly.

    A stage older than the hard time limit cannot still be running. Queued jobs may just be
    waiting in a backlog: publishing twice is harmless, because only one delivery can claim
    a job.
    """
    now = utcnow()
    stage_cutoff = now - timedelta(seconds=settings.task_hard_time_limit_s + 60)
    queue_cutoff = now - timedelta(seconds=settings.stale_queued_after_s)
    ids = session.scalars(
        select(IngestionJob.id)
        .where(
            or_(
                and_(
                    IngestionJob.status.in_([s.value for s in PROCESSING_STAGES]),
                    IngestionJob.updated_at < stage_cutoff,
                ),
                and_(
                    IngestionJob.status.in_(
                        [ProcessingStatus.QUEUED.value, ProcessingStatus.UPLOADED.value]
                    ),
                    IngestionJob.updated_at < queue_cutoff,
                ),
            )
        )
        .order_by(IngestionJob.updated_at)
        .limit(200)
    ).all()
    session.rollback()

    recovered = 0
    for job_id in ids:
        locked = lock_job(session, job_id)
        if locked is None:
            session.rollback()
            continue
        job, doc = locked
        with log_context(job_id=job.id, document_id=doc.id, tenant_id=job.tenant_id):
            if job.status == ProcessingStatus.QUEUED:
                job.updated_at = now
                session.commit()
                try:
                    queue.enqueue(job.id)
                except QueueError:
                    logger.exception("re-enqueue failed")
                    continue
            elif job.status == ProcessingStatus.UPLOADED:
                submit(session, queue, job, doc, reason="recovered")
            elif ProcessingStatus(job.status) in PROCESSING_STAGES:
                if not requeue_or_fail(
                    session, queue, settings, job, doc, TransientError("WORKER_LOST")
                ):
                    continue
            else:  # finished while we were looking
                session.rollback()
                continue
            logger.warning("stale job recovered")
            recovered += 1
    return recovered


def requeue_or_fail(
    session: Session,
    queue: JobQueue,
    settings: Settings,
    job: IngestionJob,
    document: Document,
    error: TransientError,
) -> bool:
    """Automatic retry with exponential backoff, bounded by ``max_auto_retries``."""
    if job.retry_count >= settings.max_auto_retries:
        transition(session, job, document, ProcessingStatus.FAILED, error=error)
        record_audit(
            session,
            tenant_id=job.tenant_id,
            actor_user_id=None,
            event_type="ingestion.failed",
            document_id=document.id,
            job_id=job.id,
            details={"error_code": error.code, "attempts": job.attempt},
        )
        session.commit()
        return False
    delay = min(settings.retry_backoff_base_s * 2**job.retry_count, settings.retry_backoff_max_s)
    job.retry_count += 1
    return submit(session, queue, job, document, reason=error.code, delay_seconds=delay)
