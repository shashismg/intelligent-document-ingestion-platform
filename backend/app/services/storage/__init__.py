from app.core.config import Settings, StorageBackend
from app.services.storage.base import (
    ObjectNotFoundError,
    ObjectStorage,
    StorageError,
    document_key,
)
from app.services.storage.local import LocalFileStorage
from app.services.storage.s3 import S3Storage


def build_storage(settings: Settings) -> ObjectStorage:
    if settings.storage_backend == StorageBackend.S3:
        return S3Storage(
            settings.s3_bucket,
            endpoint_url=settings.s3_endpoint_url,
            region=settings.s3_region,
            access_key_id=(
                settings.s3_access_key_id.get_secret_value() if settings.s3_access_key_id else None
            ),
            secret_access_key=(
                settings.s3_secret_access_key.get_secret_value()
                if settings.s3_secret_access_key
                else None
            ),
            server_side_encryption=settings.s3_server_side_encryption,
        )
    return LocalFileStorage(settings.local_storage_path)


__all__ = [
    "LocalFileStorage",
    "ObjectNotFoundError",
    "ObjectStorage",
    "S3Storage",
    "StorageError",
    "build_storage",
    "document_key",
]
