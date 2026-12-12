"""Fetch the original from storage and check it again before any parser opens it."""

import hashlib

from app.core.config import Settings
from app.models.enums import ProcessingStatus
from app.services.detection.detector import ZipLimits, detect
from app.services.detection.errors import FileRejectedError
from app.services.detection.formats import MIME_TYPES, primary_extension
from app.services.ingestion.errors import PermanentError, TransientError
from app.services.ingestion.pipeline import PipelineContext, StageResult
from app.services.storage import ObjectNotFoundError, ObjectStorage, StorageError

_CHUNK = 1024 * 1024


class ValidateStage:
    status = ProcessingStatus.VALIDATING

    def __init__(self, storage: ObjectStorage, settings: Settings) -> None:
        self.storage = storage
        self.zip_limits = ZipLimits(
            settings.zip_max_entries,
            settings.zip_max_uncompressed_bytes,
            settings.zip_max_compression_ratio,
        )

    def run(self, ctx: PipelineContext) -> StageResult:
        # The local name comes from the detected format, never from the user's filename.
        path = ctx.workdir / f"original{primary_extension(ctx.format)}"
        digest = hashlib.sha256()
        size = 0
        try:
            with self.storage.open(ctx.storage_key) as src, path.open("wb") as out:
                while chunk := src.read(_CHUNK):
                    digest.update(chunk)
                    size += len(chunk)
                    out.write(chunk)
        except ObjectNotFoundError as exc:
            raise PermanentError("STORED_FILE_MISSING") from exc
        except (StorageError, OSError) as exc:
            raise TransientError("STORAGE_UNAVAILABLE") from exc
        if digest.hexdigest() != ctx.checksum_sha256:
            raise PermanentError("CHECKSUM_MISMATCH")
        try:
            detection = detect(path, path.name, self.zip_limits)
        except FileRejectedError as exc:
            raise PermanentError(exc.code, exc.message) from exc
        ctx.local_path = path
        ctx.detection_details = detection.details
        return StageResult(metrics={"size_bytes": size, "mime_type": MIME_TYPES[detection.format]})

    def compensate(self, ctx: PipelineContext) -> None:
        return None
