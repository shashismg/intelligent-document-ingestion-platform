"""Operational figures from the job tables (FR-12).

A tenant administrator sees the own tenant. A platform administrator sees job health over
all tenants, with identifiers and codes only: no filenames and no document text.
"""

import math
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.time import utcnow
from app.db.base import Base
from app.db.scoping import scope_to_tenant
from app.models import Document, IngestionJob, JobStageEvent
from app.models.enums import ProcessingStatus as S
from app.services.ingestion.state_machine import PROCESSING_STAGES

# Percentiles are computed here, from the most recent events, to stay portable.
MAX_SAMPLES = 20_000
MAX_FAILURES = 20


@dataclass(frozen=True)
class StageLatency:
    stage: str
    format: str
    runs: int
    avg_ms: int
    p50_ms: int
    p95_ms: int


@dataclass(frozen=True)
class RecentFailure:
    tenant_id: uuid.UUID
    document_id: uuid.UUID
    job_id: uuid.UUID
    format: str | None
    stage: str | None
    error_code: str
    attempts: int
    occurred_at: datetime


@dataclass(frozen=True)
class IngestionMetrics:
    documents: int
    by_status: dict[str, int]
    completed_last_hour: int
    failure_rate: float | None  # failed / (completed + failed)
    automatic_retries: int
    manual_retries: int
    documents_with_warnings: int
    chunks_total: int
    avg_chunks_per_document: float | None
    failures_by_code: dict[str, int]
    stage_latency: list[StageLatency]
    recent_failures: list[RecentFailure]


def percentile(ordered: list[int], share: float) -> int:
    """Nearest-rank percentile of a sorted, non-empty list."""
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def collect(session: Session, *, tenant_id: uuid.UUID | None, days: int) -> IngestionMetrics:
    """``tenant_id=None`` means all tenants; only the platform role may ask for that.

    Documents count if they were uploaded within the last ``days`` days.
    """
    now = utcnow()
    since = now - timedelta(days=days)

    def scoped[*Ts](stmt: Select[*Ts], model: type[Base]) -> Select[*Ts]:
        return stmt if tenant_id is None else scope_to_tenant(stmt, model, tenant_id)

    by_status = {
        status: count
        for status, count in session.execute(
            scoped(select(Document.status, func.count()), Document)
            .where(Document.created_at >= since)
            .group_by(Document.status)
        )
    }
    chunks, chunked = session.execute(
        scoped(select(func.sum(Document.chunk_count), func.count(Document.chunk_count)), Document)
        .where(Document.created_at >= since)
    ).one()  # fmt: skip
    auto, manual = session.execute(
        scoped(
            select(func.sum(IngestionJob.retry_count), func.sum(IngestionJob.manual_retry_count)),
            IngestionJob,
        ).where(IngestionJob.created_at >= since)
    ).one()
    last_hour = session.scalar(
        scoped(select(func.count()).select_from(IngestionJob), IngestionJob).where(
            IngestionJob.status == S.COMPLETED.value,
            IngestionJob.completed_at >= now - timedelta(hours=1),
        )
    )
    failures = session.execute(
        scoped(select(IngestionJob, Document.detected_format), IngestionJob)
        .join(Document, Document.id == IngestionJob.document_id)
        .where(IngestionJob.status == S.FAILED.value, IngestionJob.created_at >= since)
        .order_by(IngestionJob.updated_at.desc())
    ).all()
    codes: dict[str, int] = defaultdict(int)
    for job, _ in failures:
        codes[job.error_code or "UNKNOWN"] += 1
    warnings = sum(
        1
        for (summary,) in session.execute(
            scoped(select(Document.extraction_summary), Document).where(
                Document.created_at >= since, Document.extraction_summary.is_not(None)
            )
        )
        if isinstance(summary, dict) and summary.get("warning_count")
    )
    completed, failed = by_status.get(S.COMPLETED, 0), by_status.get(S.FAILED, 0)
    finished = completed + failed
    return IngestionMetrics(
        documents=sum(by_status.values()),
        by_status=by_status,
        completed_last_hour=last_hour or 0,
        failure_rate=round(failed / finished, 4) if finished else None,
        automatic_retries=auto or 0,
        manual_retries=manual or 0,
        documents_with_warnings=warnings,
        chunks_total=chunks or 0,
        avg_chunks_per_document=round((chunks or 0) / chunked, 1) if chunked else None,
        failures_by_code=dict(sorted(codes.items(), key=lambda kv: (-kv[1], kv[0]))),
        stage_latency=_latency(session, scoped, since),
        recent_failures=[
            RecentFailure(
                tenant_id=job.tenant_id,
                document_id=job.document_id,
                job_id=job.id,
                format=fmt,
                stage=job.error_stage,
                error_code=job.error_code or "UNKNOWN",
                attempts=job.attempt,
                occurred_at=job.updated_at,
            )
            for job, fmt in failures[:MAX_FAILURES]
        ],
    )


def _latency(session: Session, scoped: Any, since: datetime) -> list[StageLatency]:
    stages = [s.value for s in PROCESSING_STAGES]
    samples: dict[tuple[str, str], list[int]] = defaultdict(list)
    for stage, fmt, duration in session.execute(
        scoped(
            select(JobStageEvent.to_status, Document.detected_format, JobStageEvent.duration_ms),
            JobStageEvent,
        )
        .join(IngestionJob, IngestionJob.id == JobStageEvent.job_id)
        .join(Document, Document.id == IngestionJob.document_id)
        .where(
            JobStageEvent.to_status.in_(stages),
            JobStageEvent.duration_ms.is_not(None),
            JobStageEvent.occurred_at >= since,
        )
        .order_by(JobStageEvent.id.desc())
        .limit(MAX_SAMPLES)
    ):
        samples[(stage, fmt or "unknown")].append(duration)
    result = []
    for (stage, fmt), values in sorted(
        samples.items(), key=lambda kv: (stages.index(kv[0][0]), kv[0][1])
    ):
        values.sort()
        result.append(
            StageLatency(
                stage=stage,
                format=fmt,
                runs=len(values),
                avg_ms=round(sum(values) / len(values)),
                p50_ms=percentile(values, 0.5),
                p95_ms=percentile(values, 0.95),
            )
        )
    return result
