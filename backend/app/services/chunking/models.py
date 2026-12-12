"""Chunk contract and stable chunk identifiers."""

import hashlib
import uuid
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# Bump when a change to any chunker or rule alters its output. It is part of every chunk ID.
POLICY_VERSION = "1"

# Fixed for the lifetime of the product: changing it orphans every stored vector.
_CHUNK_NAMESPACE = uuid.UUID("7d0c6a52-3c0e-5b1f-9a55-0f6c1d2e8b41")


class PolicyId(StrEnum):
    TABLE_ROWS = "table_rows"
    SLIDE = "slide"
    LAYOUT_OCR = "layout_ocr"
    SECTION = "section"
    RECURSIVE_TEXT = "recursive_text"


class ChunkSource(BaseModel):
    """Where the text of a chunk came from. Fields that do not apply stay empty."""

    model_config = ConfigDict(extra="forbid")

    page_start: int | None = None
    page_end: int | None = None
    slide: int | None = None
    sheet: str | None = None
    row_start: int | None = None
    row_end: int | None = None
    heading_path: list[str] = Field(default_factory=list)
    element_start: int | None = None
    element_end: int | None = None
    ocr: bool = False

    def stored(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class ChunkDraft(BaseModel):
    """What a chunker produces; identity is added afterwards, in one place."""

    text: str = Field(min_length=1)
    token_count: int = Field(ge=1)
    source: ChunkSource


class ChunkRecord(ChunkDraft):
    id: uuid.UUID
    index: int
    content_hash: str
    strategy: PolicyId
    policy_version: str


def chunk_id(
    tenant_id: uuid.UUID, document_id: uuid.UUID, policy: PolicyId, version: str, index: int
) -> uuid.UUID:
    return uuid.uuid5(_CHUNK_NAMESPACE, f"{tenant_id}:{document_id}:{policy}@{version}:{index}")


def to_records(
    drafts: list[ChunkDraft],
    *,
    tenant_id: uuid.UUID,
    document_id: uuid.UUID,
    policy: PolicyId,
    version: str = POLICY_VERSION,
) -> list[ChunkRecord]:
    return [
        ChunkRecord(
            **dict(draft),
            id=chunk_id(tenant_id, document_id, policy, version, index),
            index=index,
            content_hash=hashlib.sha256(draft.text.encode()).hexdigest(),
            strategy=policy,
            policy_version=version,
        )
        for index, draft in enumerate(drafts)
    ]
