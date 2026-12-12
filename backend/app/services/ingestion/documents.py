"""Tenant-scoped document queries. Visibility rules live here, in one place.

- tenant_user: own uploads in own tenant
- tenant_admin / platform_admin: all documents in own tenant
Platform-wide views (job health without content) are separate and come later.
"""

import uuid

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, PermissionDeniedError
from app.db.scoping import scope_to_tenant
from app.models import Chunk, Document, IngestionJob, JobStageEvent
from app.models.enums import UserRole
from app.services.auth.principal import Principal


def visible_documents[*Ts](stmt: Select[*Ts], principal: Principal) -> Select[*Ts]:
    stmt = scope_to_tenant(stmt, Document, principal.tenant_id)
    if principal.role == UserRole.TENANT_USER:
        stmt = stmt.where(Document.uploaded_by == principal.user_id)
    return stmt


def list_documents(
    session: Session, principal: Principal, *, limit: int, offset: int, status: str | None
) -> tuple[list[Document], int]:
    base = visible_documents(select(Document), principal)
    if status:
        base = base.where(Document.status == status)
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = session.scalars(
        base.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset)
    ).all()
    return list(rows), total


def get_document(session: Session, principal: Principal, document_id: uuid.UUID) -> Document:
    """404 for both "missing" and "not yours", so existence is never revealed."""
    doc = session.scalar(
        visible_documents(select(Document), principal).where(Document.id == document_id)
    )
    if doc is None:
        raise NotFoundError("Document not found.")
    return doc


def list_chunks(
    session: Session, principal: Principal, document_id: uuid.UUID, *, limit: int, offset: int
) -> tuple[list[Chunk], int]:
    """Chunks contain document text, which platform administrators may not read."""
    if principal.role == UserRole.PLATFORM_ADMIN:
        raise PermissionDeniedError("Platform administrators cannot read document content.")
    doc = get_document(session, principal, document_id)
    base = scope_to_tenant(select(Chunk), Chunk, principal.tenant_id).where(
        Chunk.document_id == doc.id
    )
    total = session.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = session.scalars(base.order_by(Chunk.chunk_index).limit(limit).offset(offset)).all()
    return list(rows), total


def get_job_for_document(session: Session, document: Document) -> IngestionJob | None:
    return session.scalar(
        select(IngestionJob).where(
            IngestionJob.document_id == document.id,
            IngestionJob.tenant_id == document.tenant_id,
        )
    )


def get_job(session: Session, principal: Principal, job_id: uuid.UUID) -> IngestionJob:
    """A job is visible exactly when its document is."""
    job = session.scalar(
        visible_documents(
            select(IngestionJob).join(Document, Document.id == IngestionJob.document_id), principal
        ).where(IngestionJob.id == job_id, IngestionJob.tenant_id == principal.tenant_id)
    )
    if job is None:
        raise NotFoundError("Job not found.")
    return job


def get_stage_events(session: Session, job: IngestionJob) -> list[JobStageEvent]:
    return list(
        session.scalars(
            select(JobStageEvent)
            .where(JobStageEvent.job_id == job.id, JobStageEvent.tenant_id == job.tenant_id)
            .order_by(JobStageEvent.occurred_at, JobStageEvent.id)
        ).all()
    )
