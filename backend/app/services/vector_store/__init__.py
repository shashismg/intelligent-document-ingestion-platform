"""Vector stores behind one interface."""

from app.core.config import Settings
from app.services.vector_store.base import VectorPoint, VectorStore, VectorStoreError

__all__ = ["VectorPoint", "VectorStore", "VectorStoreError", "build_vector_store"]


def build_vector_store(settings: Settings) -> VectorStore:
    from app.services.vector_store.qdrant import QdrantVectorStore

    return QdrantVectorStore.connect(
        settings.qdrant_url,
        api_key=settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None,
        timeout_s=settings.qdrant_timeout_s,
        prefix=settings.qdrant_collection_prefix,
    )
