"""Runs one processing attempt for one job."""

import logging
import tempfile
import traceback
import uuid
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.context import log_context
from app.models import Document, IngestionJob
from app.models.enums import ProcessingStatus
from app.services.audit import record_audit
from app.services.detection.formats import DocumentFormat
from app.services.ingestion.errors import (
    ConfigurationError,
    ProcessingError,
    TransientError,
)
from app.services.ingestion.lifecycle import lock_job, requeue_or_fail
from app.services.ingestion.pipeline import PipelineContext, Stage, StageResult
from app.services.ingestion.queue import JobQueue
from app.services.ingestion.state_machine import PROCESSING_STAGES, transition

logger = logging.getLogger(__name__)


class RunOutcome(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    RETRYING = "retrying"
    SKIPPED = "skipped"  # duplicate delivery, or the job no longer exists
    ABANDONED = "abandoned"  # cancelled, deleted or superseded while running


class _StaleRunError(Exception):
    """This attempt no longer owns the job."""


class PipelineRunner:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        queue: JobQueue,
        settings: Settings,
        stages: Sequence[Stage],
        timeout_exceptions: tuple[type[BaseException], ...] = (),
    ) -> None:
        self.session_factory = session_factory
        self.queue = queue
        self.settings = settings
        self.stages = list(stages)
        self.timeout_exceptions = timeout_exceptions

    def run(self, job_id: uuid.UUID, *, redelivered: bool = False) -> RunOutcome:
        with tempfile.TemporaryDirectory(prefix="job-") as tmp:
            ctx = self._claim(job_id, Path(tmp), redelivered=redelivered)
            if ctx is None:
                return RunOutcome.SKIPPED
            with log_context(
                job_id=ctx.job_id, document_id=ctx.document_id, tenant_id=ctx.tenant_id
            ):
                return self._execute(ctx)

    def _claim(
        self, job_id: uuid.UUID, workdir: Path, *, redelivered: bool
    ) -> PipelineContext | None:
        """Take ownership by moving QUEUED -> VALIDATING under a row lock."""
        with self.session_factory() as session:
            locked = lock_job(session, job_id)
            if locked is None:
                logger.info("job no longer exists", extra={"fields": {"job": str(job_id)}})
                return None
            job, doc = locked
            with log_context(
                job_id=job.id,
                document_id=doc.id,
                tenant_id=job.tenant_id,
                correlation_id=job.correlation_id,
            ):
                if redelivered and ProcessingStatus(job.status) in PROCESSING_STAGES:
                    # The broker redelivered because the previous worker process died.
                    requeue_or_fail(
                        session, self.queue, self.settings, job, doc, TransientError("WORKER_LOST")
                    )
                    return None
                if job.status != ProcessingStatus.QUEUED:
                    logger.info(
                        "delivery skipped", extra={"fields": {"current_status": job.status}}
                    )
                    return None
                transition(session, job, doc, ProcessingStatus.VALIDATING)
                session.commit()
            return PipelineContext(
                job_id=job.id,
                tenant_id=job.tenant_id,
                document_id=doc.id,
                attempt=job.attempt,
                filename=doc.original_filename,
                storage_key=doc.storage_key,
                checksum_sha256=doc.checksum_sha256,
                format=DocumentFormat(doc.detected_format or ""),
                workdir=workdir,
            )

    def _execute(self, ctx: PipelineContext) -> RunOutcome:
        started: list[Stage] = []
        try:
            for index, stage in enumerate(self.stages):
                started.append(stage)
                with log_context(stage=stage.status.value):
                    result = stage.run(ctx)
                if index + 1 < len(self.stages):
                    target = self.stages[index + 1].status
                elif stage.status == ProcessingStatus.INDEXING:
                    target = ProcessingStatus.COMPLETED
                else:
                    # Never report "indexed" unless the indexing stage really ran.
                    raise ConfigurationError("PIPELINE_INCOMPLETE")
                self._advance(ctx, stage.status, target, result)
            return RunOutcome.COMPLETED
        except _StaleRunError:
            logger.warning("attempt abandoned: job was cancelled, deleted or superseded")
            self._compensate(ctx, started)
            return RunOutcome.ABANDONED
        except self.timeout_exceptions:
            return self._fail(ctx, started, ConfigurationError("PROCESSING_TIMEOUT"))
        except ProcessingError as exc:
            return self._fail(ctx, started, exc)
        except OperationalError:
            return self._fail(ctx, started, TransientError("DATABASE_UNAVAILABLE"))
        except Exception as exc:
            # Library messages can quote document text: log the type and frames only.
            logger.error(
                "unexpected processing error",
                extra={
                    "fields": {
                        "exc_type": type(exc).__name__,
                        "frames": traceback.format_tb(exc.__traceback__)[-6:],
                    }
                },
            )
            return self._fail(ctx, started, ConfigurationError("INTERNAL_ERROR"))

    def _owned(
        self, session: Session, ctx: PipelineContext, expected: ProcessingStatus | None
    ) -> tuple[IngestionJob, Document]:
        locked = lock_job(session, ctx.job_id)
        if locked is None:
            raise _StaleRunError
        job, doc = locked
        status = ProcessingStatus(job.status)
        if job.attempt != ctx.attempt or status not in PROCESSING_STAGES:
            raise _StaleRunError
        if expected is not None and status != expected:
            raise _StaleRunError
        return job, doc

    def _advance(
        self,
        ctx: PipelineContext,
        current: ProcessingStatus,
        target: ProcessingStatus,
        result: StageResult,
    ) -> None:
        with self.session_factory() as session:
            job, doc = self._owned(session, ctx, current)
            for name, value in result.document_fields.items():
                setattr(doc, name, value)
            if result.persist is not None:
                result.persist(session)
            job.metrics = {**(job.metrics or {}), current.value: result.metrics}
            transition(session, job, doc, target, stage_details=result.metrics)
            if target == ProcessingStatus.COMPLETED:
                record_audit(
                    session,
                    tenant_id=ctx.tenant_id,
                    actor_user_id=None,
                    event_type="ingestion.completed",
                    document_id=ctx.document_id,
                    job_id=ctx.job_id,
                    details={"attempts": job.attempt, "chunk_count": doc.chunk_count},
                )
            session.commit()

    def _fail(
        self, ctx: PipelineContext, started: list[Stage], error: ProcessingError
    ) -> RunOutcome:
        with self.session_factory() as session:
            try:
                job, doc = self._owned(session, ctx, None)
            except _StaleRunError:
                session.rollback()
                self._compensate(ctx, started)
                return RunOutcome.ABANDONED
            logger.warning(
                "stage failed",
                extra={"fields": {"error_code": error.code, "failed_stage": job.status}},
            )
            if isinstance(error, TransientError):
                retried = requeue_or_fail(session, self.queue, self.settings, job, doc, error)
                return RunOutcome.RETRYING if retried else RunOutcome.FAILED
            transition(session, job, doc, ProcessingStatus.FAILED, error=error)
            record_audit(
                session,
                tenant_id=ctx.tenant_id,
                actor_user_id=None,
                event_type="ingestion.failed",
                document_id=ctx.document_id,
                job_id=ctx.job_id,
                details={"error_code": error.code, "attempts": job.attempt},
            )
            session.commit()
            return RunOutcome.FAILED

    def _compensate(self, ctx: PipelineContext, started: list[Stage]) -> None:
        """Clean up external writes, but only if no newer attempt owns the document."""
        with self.session_factory() as session:
            locked = lock_job(session, ctx.job_id)  # held, so a new attempt cannot start
            if locked is not None and locked[0].status != ProcessingStatus.CANCELLED:
                return
            for stage in reversed(started):
                try:
                    stage.compensate(ctx)
                except Exception as exc:
                    logger.error(
                        "cleanup failed", extra={"fields": {"exc_type": type(exc).__name__}}
                    )
