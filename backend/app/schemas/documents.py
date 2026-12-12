import uuid
from typing import Any, Literal

from pydantic import BaseModel

from app.core.time import UtcDatetime
from app.models.enums import ProcessingStatus

# Processing stages in order, for clients that render a stage tracker.
PIPELINE_STAGES: list[ProcessingStatus] = [
    ProcessingStatus.UPLOADED,
    ProcessingStatus.QUEUED,
    ProcessingStatus.VALIDATING,
    ProcessingStatus.EXTRACTING,
    ProcessingStatus.ANALYZING,
    ProcessingStatus.CHUNKING,
    ProcessingStatus.EMBEDDING,
    ProcessingStatus.INDEXING,
    ProcessingStatus.COMPLETED,
]


class ErrorInfo(BaseModel):
    code: str
    message: str
    stage: str | None = None


class DocumentSummary(BaseModel):
    id: uuid.UUID
    filename: str
    size_bytes: int
    detected_format: str | None
    status: ProcessingStatus
    uploaded_by: uuid.UUID
    created_at: UtcDatetime
    updated_at: UtcDatetime
    error: ErrorInfo | None = None


class DocumentListResponse(BaseModel):
    items: list[DocumentSummary]
    total: int
    limit: int
    offset: int


class StageEventOut(BaseModel):
    status: ProcessingStatus
    occurred_at: UtcDatetime
    duration_ms: int | None
    attempt: int
    details: dict[str, Any] | None = None


class JobOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    status: ProcessingStatus
    current_stage: str | None
    attempt: int
    retry_count: int
    manual_retry_count: int
    retryable: bool
    can_retry: bool
    can_cancel: bool
    error: ErrorInfo | None = None
    created_at: UtcDatetime
    started_at: UtcDatetime | None
    completed_at: UtcDatetime | None
    stages: list[StageEventOut]


class DocumentDetail(DocumentSummary):
    detected_mime_type: str | None
    declared_content_type: str | None
    checksum_sha256: str
    extractor_name: str | None
    extractor_version: str | None
    extractor_reason: str | None
    chunking_strategy: str | None
    chunking_policy_version: str | None
    chunking_decision: dict[str, Any] | None
    embedding_provider: str | None
    embedding_model: str | None
    embedding_reason: str | None
    extraction_summary: dict[str, Any] | None
    chunk_count: int | None
    job: JobOut | None
    pipeline_stages: list[ProcessingStatus] = PIPELINE_STAGES


class ChunkOut(BaseModel):
    id: uuid.UUID
    index: int
    text: str
    token_count: int
    source: dict[str, Any]
    strategy: str
    policy_version: str


class ChunkListResponse(BaseModel):
    items: list[ChunkOut]
    total: int
    limit: int
    offset: int


class UploadItemResult(BaseModel):
    filename: str
    outcome: Literal["accepted", "duplicate", "rejected", "failed"]
    document_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    status: ProcessingStatus | None = None
    error: ErrorInfo | None = None


class UploadResponse(BaseModel):
    results: list[UploadItemResult]


class UploadPolicy(BaseModel):
    max_file_bytes: int
    max_files_per_upload: int
    allowed_extensions: list[str]
    formats: list[str]
