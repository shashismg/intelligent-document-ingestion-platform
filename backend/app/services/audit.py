"""Audit trail (FR-12). ``details`` must hold only safe metadata: no document text."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.context import get_log_context
from app.models import AuditEvent


def record_audit(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    event_type: str,
    actor_user_id: uuid.UUID | None,
    document_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditEvent(
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            document_id=document_id,
            job_id=job_id,
            event_type=event_type,
            correlation_id=get_log_context().get("request_id"),
            safe_details=details,
        )
    )
