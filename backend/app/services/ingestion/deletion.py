"""Delete a document everywhere: vectors, stored file, then database rows.

The rows go last. If an external system fails, the document stays visible and the user can
delete it again, so nothing is left behind without a record of it. A worker that is still
processing the document notices the missing job and removes what it wrote.
"""

import logging
import uuid
from http import HTTPStatus

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.context import log_context
from app.core.errors import AppError
from app.models import Document, IngestionJob
from app.services.audit import record_audit
from app.services.auth.principal import Principal
from app.services.ingestion.documents import get_document
from app.services.ingestion.lifecycle import lock_job
from app.services.storage import ObjectStorage, StorageError
from app.services.vector_store import VectorStore, VectorStoreError

logger = logging.getLogger(__name__)


class DeletionIncompleteError(AppError):
    code = "DELETE_INCOMPLETE"
    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    user_message = "The document could not be deleted completely. Try again in a moment."


def delete_document(
    session: Session,
    storage: ObjectStorage,
    vectors: VectorStore,
    principal: Principal,
    document_id: uuid.UUID,
) -> None:
    doc = get_document(session, principal, document_id)  # tenant + visibility check
    tenant_id = principal.tenant_id
    job_id = session.scalar(
        select(IngestionJob.id).where(
            IngestionJob.document_id == doc.id, IngestionJob.tenant_id == tenant_id
        )
    )
    if job_id is not None:
        lock_job(session, job_id)  # no worker can start or finish this job meanwhile

    def audit(event_type: str) -> None:
        record_audit(
            session,
            tenant_id=tenant_id,
            actor_user_id=principal.user_id,
            event_type=event_type,
            document_id=document_id,
            job_id=job_id,
            details={"status": doc.status, "chunk_count": doc.chunk_count},
        )

    with log_context(document_id=document_id, job_id=job_id):
        try:
            vectors.delete_document(tenant_id, document_id)
            storage.delete(doc.storage_key)
        except (VectorStoreError, StorageError) as exc:
            logger.error("deletion incomplete", extra={"fields": {"exc_type": type(exc).__name__}})
            audit("document.delete_failed")
            session.commit()
            raise DeletionIncompleteError from exc
        audit("document.deleted")
        # Job, stage events and chunks follow through ON DELETE CASCADE.
        session.execute(
            delete(Document).where(Document.id == document_id, Document.tenant_id == tenant_id)
        )
        session.commit()
        logger.info("document deleted")
