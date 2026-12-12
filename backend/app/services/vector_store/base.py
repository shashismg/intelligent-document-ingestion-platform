"""Vector store interface.

Every operation takes the tenant as a required argument, and an implementation must apply
it as a filter itself. There is deliberately no method that works across tenants.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.services.embeddings.base import EmbeddingSpace


class VectorStoreError(Exception):
    """Messages must not contain document text or credentials."""

    def __init__(self, message: str, *, transient: bool, code: str = "VECTOR_STORE_ERROR") -> None:
        self.transient = transient
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class VectorPoint:
    id: uuid.UUID
    vector: Sequence[float]
    payload: dict[str, Any]


@dataclass(frozen=True)
class SearchHit:
    id: uuid.UUID
    score: float
    payload: dict[str, Any]


class VectorStore(Protocol):
    def index_document(
        self,
        space: EmbeddingSpace,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        points: Sequence[VectorPoint],
    ) -> None:
        """Make ``points`` the complete set of vectors of this document. Repeatable."""

    def delete_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> None:
        """Remove every vector of the document. Removing nothing is not an error."""

    def count_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> int: ...

    def search(
        self, space: EmbeddingSpace, tenant_id: uuid.UUID, vector: Sequence[float], limit: int = 10
    ) -> list[SearchHit]: ...

    def check(self) -> None:
        """Readiness probe; raises on failure."""
