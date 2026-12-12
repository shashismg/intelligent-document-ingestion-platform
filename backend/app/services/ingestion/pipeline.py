"""Pipeline contract: what a stage receives and returns.

Stages never touch job state. They return safe metrics and document fields, and the
runner persists those in the same transaction as the status change.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.models.enums import ProcessingStatus
from app.services.chunking.models import ChunkRecord, PolicyId
from app.services.detection.formats import DocumentFormat
from app.services.extraction.models import NormalizedDocument


@dataclass
class PipelineContext:
    """State handed from stage to stage within one attempt."""

    job_id: uuid.UUID
    tenant_id: uuid.UUID
    document_id: uuid.UUID
    attempt: int
    filename: str
    storage_key: str
    checksum_sha256: str
    format: DocumentFormat
    workdir: Path
    local_path: Path | None = None
    detection_details: dict[str, str | int] = field(default_factory=dict)
    document: NormalizedDocument | None = None
    policy: PolicyId | None = None
    chunks: list[ChunkRecord] = field(default_factory=list)
    vectors: list[Sequence[float]] = field(default_factory=list)  # one per chunk


@dataclass(frozen=True)
class StageResult:
    metrics: dict[str, Any] = field(default_factory=dict)  # counts and durations only
    document_fields: dict[str, Any] = field(default_factory=dict)
    # Runs inside the transaction that leaves the stage (e.g. replacing chunk rows).
    persist: Callable[[Session], None] | None = None


class Stage(Protocol):
    status: ProcessingStatus

    def run(self, ctx: PipelineContext) -> StageResult: ...

    def compensate(self, ctx: PipelineContext) -> None:
        """Undo external writes after the document was deleted or cancelled mid-run."""
