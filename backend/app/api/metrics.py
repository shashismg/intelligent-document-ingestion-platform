import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict

from app.api.deps import DbSession, require_roles
from app.core.time import UtcDatetime
from app.models.enums import UserRole
from app.services.auth.principal import Principal
from app.services.ingestion.queue import JobQueue
from app.services.metrics import collect

router = APIRouter(tags=["metrics"])


class _FromService(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class StageLatencyOut(_FromService):
    stage: str
    format: str
    runs: int
    avg_ms: int
    p50_ms: int
    p95_ms: int


class RecentFailureOut(_FromService):
    tenant_id: uuid.UUID
    document_id: uuid.UUID
    job_id: uuid.UUID
    format: str | None
    stage: str | None
    error_code: str
    attempts: int
    occurred_at: UtcDatetime


class PlatformHealth(BaseModel):
    """Shared infrastructure, so only shown to platform administrators."""

    queue_depth: int | None  # None: the broker could not be asked
    workers_online: int | None


class MetricsOut(_FromService):
    scope: Literal["tenant", "platform"] = "tenant"
    window_days: int = 0
    documents: int
    by_status: dict[str, int]
    completed_last_hour: int
    failure_rate: float | None
    automatic_retries: int
    manual_retries: int
    documents_with_warnings: int
    chunks_total: int
    avg_chunks_per_document: float | None
    failures_by_code: dict[str, int]
    stage_latency: list[StageLatencyOut]
    recent_failures: list[RecentFailureOut]
    platform: PlatformHealth | None = None


@router.get("/metrics", response_model=MetricsOut)
def ingestion_metrics(
    request: Request,
    principal: Annotated[
        Principal, Depends(require_roles(UserRole.TENANT_ADMIN, UserRole.PLATFORM_ADMIN))
    ],
    session: DbSession,
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> MetricsOut:
    """Ingestion health: the own tenant for tenant administrators, all tenants (without
    filenames or content) for platform administrators."""
    is_platform = principal.role == UserRole.PLATFORM_ADMIN
    figures = collect(session, tenant_id=None if is_platform else principal.tenant_id, days=days)
    out = MetricsOut.model_validate(figures)
    out.window_days = days
    if is_platform:
        queue: JobQueue = request.app.state.queue
        out.scope = "platform"
        out.platform = PlatformHealth(
            queue_depth=queue.depth(), workers_online=queue.workers_online()
        )
    return out
