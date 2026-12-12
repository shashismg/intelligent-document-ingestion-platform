import uuid
from typing import Annotated

from fastapi import APIRouter, File, Query, Request, Response, UploadFile, status

from app.api.deps import CurrentPrincipal, DbSession
from app.api.jobs import job_out
from app.core.config import Settings
from app.core.errors import AppError
from app.models import Document
from app.models.enums import ProcessingStatus
from app.schemas.documents import (
    ChunkListResponse,
    ChunkOut,
    DocumentDetail,
    DocumentListResponse,
    DocumentSummary,
    ErrorInfo,
    JobOut,
    UploadItemResult,
    UploadPolicy,
    UploadResponse,
)
from app.services.detection.formats import EXTENSIONS, DocumentFormat
from app.services.ingestion import documents as repo
from app.services.ingestion import lifecycle
from app.services.ingestion.deletion import delete_document as delete_everywhere
from app.services.ingestion.upload import handle_upload
from app.services.storage import ObjectStorage

router = APIRouter(tags=["documents"])


class TooManyFilesError(AppError):
    code = "TOO_MANY_FILES"
    status_code = 400


def _error(doc: Document) -> ErrorInfo | None:
    if not doc.error_code:
        return None
    return ErrorInfo(
        code=doc.error_code, message=doc.sanitized_error_message or "", stage=doc.error_stage
    )


def _summary(doc: Document) -> DocumentSummary:
    return DocumentSummary(
        id=doc.id,
        filename=doc.original_filename,
        size_bytes=doc.file_size_bytes,
        detected_format=doc.detected_format,
        status=ProcessingStatus(doc.status),
        uploaded_by=doc.uploaded_by,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        error=_error(doc),
    )


@router.get("/upload-policy", response_model=UploadPolicy)
def upload_policy(request: Request, _: CurrentPrincipal) -> UploadPolicy:
    """Limits and formats, so the portal can pre-validate (the server re-checks everything)."""
    settings: Settings = request.app.state.settings
    return UploadPolicy(
        max_file_bytes=settings.max_upload_bytes,
        max_files_per_upload=settings.max_files_per_upload,
        allowed_extensions=sorted(EXTENSIONS),
        formats=[f.value for f in DocumentFormat],
    )


@router.post("/documents", response_model=UploadResponse, status_code=status.HTTP_202_ACCEPTED)
def upload_documents(
    request: Request,
    principal: CurrentPrincipal,
    session: DbSession,
    files: Annotated[list[UploadFile], File(description="One or more documents")],
) -> UploadResponse:
    """Upload documents. Each file gets its own outcome: accepted, duplicate, rejected or
    failed. The response is returned after durable storage and record creation, before any
    processing."""
    settings: Settings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    if len(files) > settings.max_files_per_upload:
        raise TooManyFilesError(
            f"At most {settings.max_files_per_upload} files can be uploaded at once."
        )
    results: list[UploadItemResult] = []
    for upload in files:
        r = handle_upload(
            session,
            storage,
            request.app.state.queue,
            settings,
            principal,
            raw_filename=upload.filename,
            declared_content_type=upload.content_type,
            source=upload.file,
        )
        results.append(
            UploadItemResult(
                filename=r.filename,
                outcome=r.outcome.value,
                document_id=r.document.id if r.document else None,
                job_id=r.job.id if r.job else None,
                status=ProcessingStatus(r.document.status) if r.document else None,
                error=ErrorInfo(code=r.error_code, message=r.error_message or "")
                if r.error_code
                else None,
            )
        )
    return UploadResponse(results=results)


@router.get("/documents", response_model=DocumentListResponse)
def list_documents(
    principal: CurrentPrincipal,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    status_filter: Annotated[ProcessingStatus | None, Query(alias="status")] = None,
) -> DocumentListResponse:
    docs, total = repo.list_documents(
        session,
        principal,
        limit=limit,
        offset=offset,
        status=status_filter.value if status_filter else None,
    )
    return DocumentListResponse(
        items=[_summary(d) for d in docs], total=total, limit=limit, offset=offset
    )


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def get_document(
    request: Request, document_id: uuid.UUID, principal: CurrentPrincipal, session: DbSession
) -> DocumentDetail:
    doc = repo.get_document(session, principal, document_id)
    job = repo.get_job_for_document(session, doc)
    return DocumentDetail(
        **_summary(doc).model_dump(),
        detected_mime_type=doc.detected_mime_type,
        declared_content_type=doc.declared_content_type,
        checksum_sha256=doc.checksum_sha256,
        extractor_name=doc.extractor_name,
        extractor_version=doc.extractor_version,
        extractor_reason=doc.extractor_reason,
        chunking_strategy=doc.chunking_strategy,
        chunking_policy_version=doc.chunking_policy_version,
        chunking_decision=doc.chunking_decision,
        embedding_provider=doc.embedding_provider,
        embedding_model=doc.embedding_model,
        embedding_reason=doc.embedding_reason,
        extraction_summary=doc.extraction_summary,
        chunk_count=doc.chunk_count,
        job=job_out(session, job, request.app.state.settings) if job else None,
    )


@router.get("/documents/{document_id}/chunks", response_model=ChunkListResponse)
def list_chunks(
    document_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ChunkListResponse:
    """The indexed chunks of a completed document, in document order."""
    chunks, total = repo.list_chunks(session, principal, document_id, limit=limit, offset=offset)
    return ChunkListResponse(
        items=[
            ChunkOut(
                id=c.id,
                index=c.chunk_index,
                text=c.text,
                token_count=c.token_count,
                source=c.source_location,
                strategy=c.strategy,
                policy_version=c.policy_version,
            )
            for c in chunks
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    request: Request, document_id: uuid.UUID, principal: CurrentPrincipal, session: DbSession
) -> Response:
    """Delete the document, its stored file, chunks and vectors. Cannot be undone."""
    state = request.app.state
    delete_everywhere(session, state.storage, state.vector_store, principal, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/documents/{document_id}/retry",
    response_model=JobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_document(
    request: Request, document_id: uuid.UUID, principal: CurrentPrincipal, session: DbSession
) -> JobOut:
    """Queue a failed or cancelled document again. 409 if the failure is permanent."""
    settings: Settings = request.app.state.settings
    job = lifecycle.retry_document(
        session, request.app.state.queue, settings, principal, document_id
    )
    return job_out(session, job, settings)


@router.post("/documents/{document_id}/cancel", response_model=JobOut)
def cancel_document(
    request: Request, document_id: uuid.UUID, principal: CurrentPrincipal, session: DbSession
) -> JobOut:
    """Stop a document that is waiting or being processed."""
    job = lifecycle.cancel_document(session, principal, document_id)
    return job_out(session, job, request.app.state.settings)
