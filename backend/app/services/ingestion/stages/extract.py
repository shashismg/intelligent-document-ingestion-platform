"""Route the file to its extractor and record what was found."""

from collections import Counter
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.models.enums import ProcessingStatus
from app.services.extraction.base import ExtractionSource, ExtractorRegistry, limit_error
from app.services.extraction.models import NormalizedDocument
from app.services.ingestion.errors import PermanentError
from app.services.ingestion.pipeline import PipelineContext, StageResult

MAX_STORED_WARNINGS = 50


def summarize(doc: NormalizedDocument) -> dict[str, Any]:
    """Counts, warnings and positions only: no document text."""
    stats = doc.stats.model_dump(exclude_none=True)
    return {
        **stats,
        "element_count": len(doc.elements),
        "elements_by_type": dict(sorted(Counter(e.type.value for e in doc.elements).items())),
        "char_count": doc.char_count,
        "warning_count": len(doc.warnings),
        "warnings": [w.model_dump(exclude_none=True) for w in doc.warnings[:MAX_STORED_WARNINGS]],
    }


class ExtractStage:
    status = ProcessingStatus.EXTRACTING

    def __init__(self, registry: ExtractorRegistry, settings: Settings) -> None:
        self.registry = registry
        self.max_chars = settings.max_text_chars

    def run(self, ctx: PipelineContext) -> StageResult:
        if ctx.local_path is None:
            raise RuntimeError("validation must run before extraction")
        extractor = self.registry.get(ctx.format)
        try:
            doc = extractor.extract(
                ExtractionSource(ctx.local_path, ctx.format, ctx.detection_details)
            )
        except ValidationError:
            # An adapter bug, not a bad file. Pydantic messages quote input, so drop them.
            raise RuntimeError(f"{extractor.name} returned an invalid document") from None
        if not doc.elements:
            raise PermanentError("NO_EXTRACTABLE_TEXT")
        if doc.char_count > self.max_chars:
            raise limit_error("characters of text", doc.char_count, self.max_chars)
        ctx.document = doc
        return StageResult(
            metrics={
                "extractor": doc.extractor_name,
                "elements": len(doc.elements),
                "characters": doc.char_count,
                "warnings": len(doc.warnings),
                "pages": doc.stats.page_count or doc.stats.slide_count or doc.stats.sheet_count,
                "ocr_pages": len(doc.stats.ocr_pages),
            },
            document_fields={
                "extractor_name": doc.extractor_name,
                "extractor_version": doc.extractor_version,
                "extractor_reason": doc.extractor_reason or None,
                "extraction_summary": summarize(doc),
            },
        )

    def compensate(self, ctx: PipelineContext) -> None:
        return None
