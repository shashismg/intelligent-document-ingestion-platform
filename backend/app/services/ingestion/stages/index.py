"""Write vectors, then chunk rows together with the ``completed`` status.

The document is only reported as completed after the vector store confirmed the write. If
the process dies in between, a retry writes the same IDs again.
"""

from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from app.models import Chunk
from app.models.enums import ProcessingStatus
from app.services.detection.formats import MIME_TYPES
from app.services.embeddings import EmbeddingSpace
from app.services.ingestion.errors import ConfigurationError, TransientError
from app.services.ingestion.pipeline import PipelineContext, StageResult
from app.services.vector_store import VectorPoint, VectorStore, VectorStoreError

_INSERT_BATCH = 500


class IndexStage:
    status = ProcessingStatus.INDEXING

    def __init__(self, store: VectorStore, space: EmbeddingSpace) -> None:
        self.store = store
        self.space = space

    def run(self, ctx: PipelineContext) -> StageResult:
        if not ctx.chunks or len(ctx.vectors) != len(ctx.chunks):
            raise RuntimeError("embedding must run before indexing")
        points = [
            VectorPoint(
                id=chunk.id,
                vector=vector,
                payload={
                    "chunk_id": str(chunk.id),
                    "chunk_index": chunk.index,
                    "text": chunk.text,
                    "content_hash": chunk.content_hash,
                    "source": chunk.source.stored(),
                    "filename": ctx.filename,
                    "format": ctx.format.value,
                    "content_type": MIME_TYPES[ctx.format],
                    "strategy": chunk.strategy.value,
                    "policy_version": chunk.policy_version,
                    "embedding_provider": self.space.provider,
                    "embedding_model": self.space.model,
                },
            )
            for chunk, vector in zip(ctx.chunks, ctx.vectors, strict=True)
        ]
        try:
            self.store.index_document(self.space, ctx.tenant_id, ctx.document_id, points)
        except VectorStoreError as exc:
            if exc.transient:
                raise TransientError("VECTOR_STORE_UNAVAILABLE") from exc
            raise ConfigurationError(exc.code) from exc
        return StageResult(
            metrics={"vectors": len(points)},
            document_fields={"chunk_count": len(points)},
            persist=lambda session: _replace_chunks(session, ctx),
        )

    def compensate(self, ctx: PipelineContext) -> None:
        self.store.delete_document(ctx.tenant_id, ctx.document_id)


def _replace_chunks(session: Session, ctx: PipelineContext) -> None:
    session.execute(
        delete(Chunk).where(Chunk.tenant_id == ctx.tenant_id, Chunk.document_id == ctx.document_id)
    )
    rows = [
        {
            "id": c.id,
            "tenant_id": ctx.tenant_id,
            "document_id": ctx.document_id,
            "chunk_index": c.index,
            "text": c.text,
            "content_hash": c.content_hash,
            "token_count": c.token_count,
            "source_location": c.source.stored(),
            "strategy": c.strategy.value,
            "policy_version": c.policy_version,
        }
        for c in ctx.chunks
    ]
    for start in range(0, len(rows), _INSERT_BATCH):
        session.execute(insert(Chunk), rows[start : start + _INSERT_BATCH])
