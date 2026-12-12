"""Builds the configured pipeline."""

from functools import lru_cache

from app.core.config import Settings
from app.services.chunking.packing import ChunkBuilder, ChunkSizes
from app.services.chunking.selector import PolicySelector, parse_overrides
from app.services.embeddings import EmbeddingProvider
from app.services.extraction.factory import build_registry
from app.services.ingestion.pipeline import Stage
from app.services.ingestion.stages.analyze import AnalyzeStage
from app.services.ingestion.stages.chunk import ChunkStage
from app.services.ingestion.stages.embed import EmbedStage
from app.services.ingestion.stages.extract import ExtractStage
from app.services.ingestion.stages.index import IndexStage
from app.services.ingestion.stages.validate import ValidateStage
from app.services.storage import ObjectStorage
from app.services.vector_store import VectorStore


def build_stages(
    settings: Settings,
    storage: ObjectStorage,
    provider: EmbeddingProvider,
    store: VectorStore,
) -> list[Stage]:
    sizes = ChunkSizes(settings.chunk_target_tokens, settings.chunk_overlap_tokens)
    selector = PolicySelector(
        parse_overrides(settings.chunking_policy_overrides),
        classifier_enabled=settings.policy_classifier_enabled,
    )

    @lru_cache(maxsize=1)
    def builder() -> ChunkBuilder:  # late: needs the tokenizer of the embedding model
        return ChunkBuilder(provider.token_counter(), sizes)

    return [
        ValidateStage(storage, settings),
        ExtractStage(build_registry(settings), settings),
        AnalyzeStage(selector),
        ChunkStage(builder, settings.max_chunks_per_document),
        EmbedStage(provider),
        IndexStage(store, provider.space),
    ]
