"""Qdrant adapter.

One collection per embedding model, shared by all tenants. The tenant is written by this
adapter into every payload and is part of every filter, whatever the caller passes.
"""

import re
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ApiException, UnexpectedResponse

from app.services.embeddings.base import EmbeddingSpace
from app.services.vector_store.base import SearchHit, VectorPoint, VectorStoreError

_UPSERT_BATCH = 128


@contextmanager
def _mapped_errors() -> Iterator[None]:
    """Responses may quote the request, so only the status or type is kept."""
    try:
        yield
    except UnexpectedResponse as exc:
        status = exc.status_code or 0
        raise VectorStoreError(
            f"vector store answered {status}", transient=status >= 500 or status in (408, 429)
        ) from None
    except (ApiException, ConnectionError, TimeoutError) as exc:
        raise VectorStoreError(
            f"vector store unreachable ({type(exc).__name__})",
            transient=True,
            code="VECTOR_STORE_UNAVAILABLE",
        ) from None


def _match(key: str, value: uuid.UUID) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=str(value)))


def _document_filter(tenant_id: uuid.UUID, document_id: uuid.UUID) -> models.Filter:
    return models.Filter(must=[_match("tenant_id", tenant_id), _match("document_id", document_id)])


class QdrantVectorStore:
    def __init__(self, client: QdrantClient, prefix: str = "chunks") -> None:
        if not re.fullmatch(r"[a-z0-9-]+", prefix):
            raise ValueError("collection prefix may only contain a-z, 0-9 and -")
        self.client = client
        self.prefix = prefix
        self._ready: set[str] = set()

    @classmethod
    def connect(
        cls, url: str, *, api_key: str | None, timeout_s: int, prefix: str
    ) -> "QdrantVectorStore":
        # The compatibility check would contact the server while the process starts.
        client = QdrantClient(
            url=url, api_key=api_key, timeout=timeout_s, check_compatibility=False
        )
        return cls(client, prefix)

    def collection_name(self, space: EmbeddingSpace) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", space.model.lower()).strip("-")
        return f"{self.prefix}__{slug}__{space.dimension}"

    def _collections(self) -> list[str]:
        """All collections of this platform, including those of earlier models."""
        names = [c.name for c in self.client.get_collections().collections]
        return [n for n in names if n.startswith(f"{self.prefix}__")]

    def _ensure(self, space: EmbeddingSpace) -> str:
        name = self.collection_name(space)
        if name in self._ready:
            return name
        if not self.client.collection_exists(name):
            try:
                self.client.create_collection(
                    name,
                    vectors_config=models.VectorParams(
                        size=space.dimension, distance=models.Distance.COSINE
                    ),
                )
            except UnexpectedResponse as exc:
                if exc.status_code != 409:  # another worker was faster
                    raise
        vectors = self.client.get_collection(name).config.params.vectors
        if not isinstance(vectors, models.VectorParams) or vectors.size != space.dimension:
            raise VectorStoreError(
                "collection has another vector size",
                transient=False,
                code="EMBEDDING_DIMENSION_MISMATCH",
            )
        # Repeatable. Also completes a set-up that was interrupted halfway.
        self.client.create_payload_index(
            name,
            "tenant_id",
            models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True),
        )
        self.client.create_payload_index(name, "document_id", models.PayloadSchemaType.KEYWORD)
        self._ready.add(name)
        return name

    def index_document(
        self,
        space: EmbeddingSpace,
        tenant_id: uuid.UUID,
        document_id: uuid.UUID,
        points: Sequence[VectorPoint],
    ) -> None:
        if any(len(p.vector) != space.dimension for p in points):
            raise VectorStoreError(
                "vector has the wrong size", transient=False, code="EMBEDDING_DIMENSION_MISMATCH"
            )
        owner = {"tenant_id": str(tenant_id), "document_id": str(document_id)}
        with _mapped_errors():
            name = self._ensure(space)
            for start in range(0, len(points), _UPSERT_BATCH):
                batch = points[start : start + _UPSERT_BATCH]
                result = self.client.upsert(
                    name,
                    points=[
                        models.PointStruct(
                            id=str(p.id),
                            vector=list(p.vector),
                            payload={**p.payload, **owner},  # owner last: cannot be overridden
                        )
                        for p in batch
                    ],
                    wait=True,
                )
                if result.status != models.UpdateStatus.COMPLETED:
                    raise VectorStoreError("write was not confirmed", transient=True)
            # New points first, then the leftovers of an earlier run or chunking policy.
            stale = _document_filter(tenant_id, document_id)
            stale.must_not = [models.HasIdCondition(has_id=[str(p.id) for p in points])]
            self.client.delete(name, points_selector=stale, wait=True)
            for other in self._collections():
                if other != name:
                    self._delete(other, tenant_id, document_id)

    def _delete(self, collection: str, tenant_id: uuid.UUID, document_id: uuid.UUID) -> None:
        self.client.delete(
            collection, points_selector=_document_filter(tenant_id, document_id), wait=True
        )

    def delete_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> None:
        with _mapped_errors():
            for name in self._collections():
                self._delete(name, tenant_id, document_id)

    def count_document(self, tenant_id: uuid.UUID, document_id: uuid.UUID) -> int:
        with _mapped_errors():
            return sum(
                self.client.count(
                    name, count_filter=_document_filter(tenant_id, document_id), exact=True
                ).count
                for name in self._collections()
            )

    def search(
        self, space: EmbeddingSpace, tenant_id: uuid.UUID, vector: Sequence[float], limit: int = 10
    ) -> list[SearchHit]:
        with _mapped_errors():
            name = self.collection_name(space)
            if not self.client.collection_exists(name):
                return []
            points: list[Any] = self.client.query_points(
                name,
                query=list(vector),
                query_filter=models.Filter(must=[_match("tenant_id", tenant_id)]),
                limit=limit,
                with_payload=True,
            ).points
        return [SearchHit(uuid.UUID(str(p.id)), p.score, p.payload or {}) for p in points]

    def check(self) -> None:
        with _mapped_errors():
            self.client.get_collections()
