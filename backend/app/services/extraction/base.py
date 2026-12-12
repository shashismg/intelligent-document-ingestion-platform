"""Extractor interface and registry. Routing knows nothing about implementations."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from app.services.detection.formats import DocumentFormat
from app.services.extraction.models import NormalizedDocument
from app.services.ingestion.errors import PermanentError


@dataclass(frozen=True)
class ExtractionSource:
    path: Path
    format: DocumentFormat
    details: dict[str, str | int] = field(default_factory=dict)  # from detection


class Extractor(Protocol):
    name: str
    version: str

    def extract(self, source: ExtractionSource) -> NormalizedDocument: ...


class ExtractorRegistry:
    """Maps formats to extractors. Factories run on first use, since some load models."""

    def __init__(self) -> None:
        self._factories: dict[DocumentFormat, Callable[[], Extractor]] = {}
        self._instances: dict[Callable[[], Extractor], Extractor] = {}

    def register(self, factory: Callable[[], Extractor], *formats: DocumentFormat) -> None:
        for fmt in formats:
            if fmt in self._factories:
                raise ValueError(f"extractor for {fmt.value} already registered")
            self._factories[fmt] = factory

    @property
    def formats(self) -> frozenset[DocumentFormat]:
        return frozenset(self._factories)

    def get(self, fmt: DocumentFormat) -> Extractor:
        factory = self._factories.get(fmt)
        if factory is None:
            raise PermanentError("UNSUPPORTED_FORMAT")
        if factory not in self._instances:
            self._instances[factory] = factory()
        return self._instances[factory]


def limit_error(what: str, actual: int, limit: int) -> PermanentError:
    return PermanentError(
        "LIMIT_EXCEEDED", f"The document has {actual:,} {what}; the limit is {limit:,}."
    )
