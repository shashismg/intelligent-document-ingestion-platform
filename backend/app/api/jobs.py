import uuid

from fastapi import APIRouter, Request
from sqlalchemy.orm import Session

from app.api.deps import CurrentPrincipal, DbSession
from app.core.config import Settings
from app.models import IngestionJob
from app.models.enums import ProcessingStatus
from app.schemas.documents import ErrorInfo, JobOut, StageEventOut
from app.services.ingestion import documents as repo
from app.services.ingestion.state_machine import can_transition

router = APIRouter(tags=["jobs"])


def job_out(session: Session, job: IngestionJob, settings: Settings) -> JobOut:
    status = ProcessingStatus(job.status)
    can_retry = (
        status == ProcessingStatus.CANCELLED
        or (status == ProcessingStatus.FAILED and job.retryable)
    ) and job.manual_retry_count < settings.max_manual_retries
    return JobOut(
        id=job.id,
        document_id=job.document_id,
        status=status,
        current_stage=job.current_stage,
        attempt=job.attempt,
        retry_count=job.retry_count,
        manual_retry_count=job.manual_retry_count,
        retryable=job.retryable,
        can_retry=can_retry,
        can_cancel=can_transition(status, ProcessingStatus.CANCELLED),
        error=ErrorInfo(
            code=job.error_code, message=job.sanitized_error_message or "", stage=job.error_stage
        )
        if job.error_code
        else None,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        stages=[
            StageEventOut(
                status=ProcessingStatus(e.to_status),
                occurred_at=e.occurred_at,
                duration_ms=e.duration_ms,
                attempt=e.attempt,
                details=e.details,
            )
            for e in repo.get_stage_events(session, job)
        ],
    )


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(
    request: Request, job_id: uuid.UUID, principal: CurrentPrincipal, session: DbSession
) -> JobOut:
    """Job status and stage history, including earlier attempts."""
    job = repo.get_job(session, principal, job_id)
    return job_out(session, job, request.app.state.settings)
