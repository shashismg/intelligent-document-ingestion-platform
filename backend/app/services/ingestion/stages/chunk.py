"""Divide the document into chunks with stable identifiers."""

from collections.abc import Callable

from app.models.enums import ProcessingStatus
from app.services.chunking.chunkers import build_chunker
from app.services.chunking.models import to_records
from app.services.chunking.packing import ChunkBuilder
from app.services.embeddings import EmbeddingError
from app.services.extraction.base import limit_error
from app.services.ingestion.errors import ConfigurationError, PermanentError
from app.services.ingestion.pipeline import PipelineContext, StageResult


class ChunkStage:
    status = ProcessingStatus.CHUNKING

    def __init__(self, builder: Callable[[], ChunkBuilder], max_chunks: int) -> None:
        self.builder = builder  # called late: the tokenizer belongs to the embedding model
        self.max_chunks = max_chunks

    def run(self, ctx: PipelineContext) -> StageResult:
        if ctx.document is None or ctx.policy is None:
            raise RuntimeError("analysis must run before chunking")
        try:
            builder = self.builder()
        except EmbeddingError as exc:  # the tokenizer comes with the embedding model
            raise ConfigurationError("EMBEDDING_FAILED") from exc
        drafts = build_chunker(ctx.policy, builder).chunk(ctx.document)
        if not drafts:
            raise PermanentError("NO_EXTRACTABLE_TEXT")
        if len(drafts) > self.max_chunks:
            raise limit_error("chunks", len(drafts), self.max_chunks)
        ctx.chunks = to_records(
            drafts, tenant_id=ctx.tenant_id, document_id=ctx.document_id, policy=ctx.policy
        )
        tokens = [c.token_count for c in ctx.chunks]
        return StageResult(
            metrics={
                "chunks": len(tokens),
                "tokens_total": sum(tokens),
                "tokens_min": min(tokens),
                "tokens_max": max(tokens),
            }
        )

    def compensate(self, ctx: PipelineContext) -> None:
        return None
