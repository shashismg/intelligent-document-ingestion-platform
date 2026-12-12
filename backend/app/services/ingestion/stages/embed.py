"""One vector per chunk, checked before anything is stored."""

import math
import time
from collections.abc import Sequence

from app.models.enums import ProcessingStatus
from app.services.embeddings import EmbeddingError, EmbeddingProvider
from app.services.ingestion.errors import ConfigurationError, TransientError
from app.services.ingestion.pipeline import PipelineContext, StageResult


class EmbedStage:
    status = ProcessingStatus.EMBEDDING

    def __init__(self, provider: EmbeddingProvider) -> None:
        self.provider = provider

    def run(self, ctx: PipelineContext) -> StageResult:
        if not ctx.chunks:
            raise RuntimeError("chunking must run before embedding")
        space = self.provider.space
        size = self.provider.batch_size
        vectors: list[Sequence[float]] = []
        slowest = 0.0
        for start in range(0, len(ctx.chunks), size):
            texts = [c.text for c in ctx.chunks[start : start + size]]
            began = time.perf_counter()
            try:
                batch = self.provider.embed(texts)
            except EmbeddingError as exc:
                if exc.transient:
                    raise TransientError("EMBEDDING_UNAVAILABLE") from exc
                raise ConfigurationError("EMBEDDING_FAILED") from exc
            slowest = max(slowest, time.perf_counter() - began)
            if len(batch) != len(texts):
                raise ConfigurationError("EMBEDDING_FAILED")
            for vector in batch:
                if len(vector) != space.dimension:
                    raise ConfigurationError("EMBEDDING_DIMENSION_MISMATCH")
                if not all(map(math.isfinite, vector)):
                    raise ConfigurationError("EMBEDDING_FAILED")
            vectors.extend(batch)
        ctx.vectors = vectors
        return StageResult(
            metrics={
                "provider": space.provider,
                "model": space.model,
                "vectors": len(vectors),
                "batches": -(-len(vectors) // size),
                "slowest_batch_ms": round(slowest * 1000),
            },
            document_fields={
                "embedding_provider": space.provider,
                "embedding_model": space.model,
                "embedding_reason": self._reason(max(c.token_count for c in ctx.chunks)),
            },
        )

    def _reason(self, longest: int) -> str:
        limit = self.provider.token_counter().max_tokens
        return (
            "All documents use the same configured model, because a search can only compare "
            f"vectors from one model. {self.provider.about} It reads up to {limit} tokens at "
            f"once; the longest chunk here has {longest}, so nothing is cut off."
        )

    def compensate(self, ctx: PipelineContext) -> None:
        return None
