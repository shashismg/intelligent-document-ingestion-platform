"""Builds the configured pipeline."""

from app.core.config import Settings
from app.services.extraction.factory import build_registry
from app.services.ingestion.pipeline import Stage
from app.services.ingestion.stages.extract import ExtractStage
from app.services.ingestion.stages.validate import ValidateStage
from app.services.storage import ObjectStorage


def build_stages(settings: Settings, storage: ObjectStorage) -> list[Stage]:
    # Analysis, chunking, embedding and indexing follow in later milestones.
    # Until then the runner fails jobs with PIPELINE_INCOMPLETE instead of completing them.
    return [
        ValidateStage(storage, settings),
        ExtractStage(build_registry(settings), settings),
    ]
