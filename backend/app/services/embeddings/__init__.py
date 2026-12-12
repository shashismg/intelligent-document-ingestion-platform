"""Embedding providers behind one interface."""

from app.core.config import Settings
from app.services.embeddings.base import EmbeddingError, EmbeddingProvider, EmbeddingSpace

__all__ = ["EmbeddingError", "EmbeddingProvider", "EmbeddingSpace", "build_embedding_provider"]


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "fastembed":
        # Imported here: only the worker image contains the model libraries.
        from app.services.embeddings.fastembed_provider import FastEmbedProvider

        return FastEmbedProvider(
            settings.embedding_model,
            cache_dir=settings.embedding_cache_path,
            batch_size=settings.embedding_batch_size,
            threads=settings.embedding_threads,
        )
    raise ValueError(f"unknown embedding provider: {settings.embedding_provider}")
