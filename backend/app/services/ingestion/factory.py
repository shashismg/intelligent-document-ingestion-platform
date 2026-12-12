"""Builds the configured pipeline."""

from app.core.config import Settings
from app.services.ingestion.pipeline import Stage
from app.services.ingestion.stages.validate import ValidateStage
from app.services.storage import ObjectStorage


def build_stages(settings: Settings, storage: ObjectStorage) -> list[Stage]:
    # Extraction, analysis, chunking, embedding and indexing follow in later milestones.
    # Until then the runner fails jobs with PIPELINE_INCOMPLETE instead of completing them.
    return [ValidateStage(storage, settings)]
