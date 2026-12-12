"""Upload use case: validate, checksum, store, record. No document parsing here.

Steps per file: spool to a temp file with a hard size cap while hashing, detect the real
format, deduplicate within (tenant, uploader), store under a generated key, then insert
the document, job, initial stage event and audit event in one transaction. If the DB
write fails after the object was stored, the object is deleted again.
"""

import hashlib
import logging
import tempfile
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.context import get_log_context, log_context
from app.models import Document, IngestionJob, JobStageEvent
from app.models.enums import ProcessingStatus
from app.services.audit import record_audit
from app.services.auth.principal import Principal
from app.services.detection.detector import ZipLimits, detect
from app.services.detection.errors import FileRejectedError
from app.services.ingestion.filenames import sanitize_display_name
from app.services.ingestion.lifecycle import submit
from app.services.ingestion.queue import JobQueue
from app.services.storage import ObjectStorage, StorageError, document_key

logger = logging.getLogger(__name__)

_COPY_CHUNK = 1024 * 1024


class UploadOutcome(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"  # permanent: the file itself is not acceptable
    FAILED = "failed"  # temporary server-side problem: the user may try again


@dataclass(frozen=True)
class UploadResult:
    filename: str
    outcome: UploadOutcome
    document: Document | None = None
    job: IngestionJob | None = None
    error_code: str | None = None
    error_message: str | None = None


def _spool(source: BinaryIO, max_bytes: int, tmp_dir: Path) -> tuple[Path, int, str]:
    """Copy to a temp file, enforcing the size cap while streaming. Returns path, size, sha256."""
    digest = hashlib.sha256()
    size = 0
    fd, name = tempfile.mkstemp(dir=tmp_dir, prefix="upload-")
    path = Path(name)
    try:
        with open(fd, "wb") as out:  # noqa: PTH123 (fd, not a path)
            while chunk := source.read(_COPY_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise FileRejectedError(
                        "FILE_TOO_LARGE",
                        f"The file exceeds the maximum size of {max_bytes // (1024 * 1024)} MB.",
                    )
                digest.update(chunk)
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path, size, digest.hexdigest()


def _find_duplicate(session: Session, principal: Principal, checksum: str) -> Document | None:
    return session.scalar(
        select(Document).where(
            Document.tenant_id == principal.tenant_id,
            Document.uploaded_by == principal.user_id,
            Document.checksum_sha256 == checksum,
        )
    )


def _job_of(session: Session, doc: Document) -> IngestionJob | None:
    return session.scalar(
        select(IngestionJob).where(
            IngestionJob.document_id == doc.id, IngestionJob.tenant_id == doc.tenant_id
        )
    )


def handle_upload(
    session: Session,
    storage: ObjectStorage,
    queue: JobQueue,
    settings: Settings,
    principal: Principal,
    *,
    raw_filename: str | None,
    declared_content_type: str | None,
    source: BinaryIO,
) -> UploadResult:
    filename = sanitize_display_name(raw_filename)
    zip_limits = ZipLimits(
        settings.zip_max_entries,
        settings.zip_max_uncompressed_bytes,
        settings.zip_max_compression_ratio,
    )
    with tempfile.TemporaryDirectory(prefix="ingest-") as tmp:
        try:
            path, size, checksum = _spool(source, settings.max_upload_bytes, Path(tmp))
            detection = detect(path, filename, zip_limits)
        except FileRejectedError as exc:
            logger.info("upload rejected", extra={"fields": {"error_code": exc.code}})
            record_audit(
                session,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                event_type="document.upload_rejected",
                details={"error_code": exc.code},
            )
            session.commit()
            return UploadResult(
                filename, UploadOutcome.REJECTED, error_code=exc.code, error_message=exc.message
            )

        existing = _find_duplicate(session, principal, checksum)
        if existing is not None:
            return UploadResult(
                filename, UploadOutcome.DUPLICATE, existing, _job_of(session, existing)
            )

        document_id = uuid.uuid4()
        key = document_key(principal.tenant_id, document_id)
        with log_context(document_id=document_id):
            try:
                storage.put_file(key, path, detection.mime_type)
            except StorageError:
                logger.exception("object storage write failed")
                return UploadResult(
                    filename,
                    UploadOutcome.FAILED,
                    error_code="STORAGE_UNAVAILABLE",
                    error_message="The file could not be stored. Try again later.",
                )

            doc = Document(
                id=document_id,
                tenant_id=principal.tenant_id,
                uploaded_by=principal.user_id,
                original_filename=filename,
                storage_key=key,
                declared_content_type=(declared_content_type or "")[:255] or None,
                detected_mime_type=detection.mime_type,
                detected_format=detection.format.value,
                file_size_bytes=size,
                checksum_sha256=checksum,
                status=ProcessingStatus.UPLOADED.value,
            )
            job = IngestionJob(
                id=uuid.uuid4(),
                tenant_id=principal.tenant_id,
                document_id=document_id,
                status=ProcessingStatus.UPLOADED.value,
                current_stage=ProcessingStatus.UPLOADED.value,
                correlation_id=get_log_context().get("request_id", uuid.uuid4().hex),
            )
            session.add(doc)
            session.add(job)
            session.flush()
            session.add(
                JobStageEvent(
                    tenant_id=principal.tenant_id,
                    job_id=job.id,
                    attempt=1,
                    from_status=None,
                    to_status=ProcessingStatus.UPLOADED.value,
                    details={"size_bytes": size, "format": detection.format.value},
                )
            )
            record_audit(
                session,
                tenant_id=principal.tenant_id,
                actor_user_id=principal.user_id,
                event_type="document.uploaded",
                document_id=document_id,
                job_id=job.id,
                details={"format": detection.format.value, "size_bytes": size},
            )
            try:
                session.commit()
            except IntegrityError:
                # Concurrent identical upload won the unique (tenant, uploader, checksum) race.
                session.rollback()
                storage.delete(key)
                existing = _find_duplicate(session, principal, checksum)
                if existing is None:
                    raise
                return UploadResult(
                    filename, UploadOutcome.DUPLICATE, existing, _job_of(session, existing)
                )
            except Exception:
                session.rollback()
                storage.delete(key)  # don't leave an orphaned object behind
                raise
            logger.info(
                "document uploaded",
                extra={
                    "fields": {
                        "format": detection.format.value,
                        "size_bytes": size,
                        "job_id": str(job.id),
                    }
                },
            )
            with log_context(job_id=job.id):
                submit(session, queue, job, doc)
            return UploadResult(filename, UploadOutcome.ACCEPTED, doc, job)
