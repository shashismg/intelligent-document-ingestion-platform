"""Normalized document: the one shape every extractor returns and every chunker reads."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.detection.formats import DocumentFormat


class ElementType(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    TABLE = "table"
    CODE = "code"
    CAPTION = "caption"
    SLIDE_NOTES = "slide_notes"
    OCR_TEXT = "ocr_text"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceLocation(_Strict):
    """Where an element came from. Only fields that apply to the format are set.

    ``row_*`` are 1-based: sheet rows for XLSX, records for CSV, lines for text files.
    """

    page: int | None = Field(default=None, ge=1)
    slide: int | None = Field(default=None, ge=1)
    sheet: str | None = None
    row_start: int | None = Field(default=None, ge=1)
    row_end: int | None = Field(default=None, ge=1)
    heading_path: list[str] = Field(default_factory=list)
    bbox: tuple[float, float, float, float] | None = None  # left, top, right, bottom

    @model_validator(mode="after")
    def _rows_ordered(self) -> Self:
        if self.row_start and self.row_end and self.row_end < self.row_start:
            raise ValueError("row_end before row_start")
        return self


class TableData(_Strict):
    """``columns`` is empty when the source has no recognisable header row."""

    columns: list[str] = Field(default_factory=list)
    rows: list[list[str]]
    first_data_row: int | None = Field(default=None, ge=1)  # source row of rows[0]

    @model_validator(mode="after")
    def _rectangular(self) -> Self:
        widths = {len(r) for r in self.rows}
        if self.columns:
            widths.add(len(self.columns))
        if len(widths) > 1:
            raise ValueError("table rows have different widths")
        return self


class Element(_Strict):
    index: int = Field(ge=0)
    type: ElementType
    text: str
    source: SourceLocation
    level: int | None = Field(default=None, ge=1)  # headings only
    table: TableData | None = None
    ocr: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.type == ElementType.TABLE) != (self.table is not None):
            raise ValueError("table data must be present exactly for table elements")
        if self.type != ElementType.TABLE and not self.text.strip():
            raise ValueError("empty text element")
        return self


class ExtractionWarning(_Strict):
    """Something was skipped or uncertain. Messages must not quote document text."""

    code: str
    message: str
    page: int | None = None
    slide: int | None = None
    sheet: str | None = None


class DocumentStats(_Strict):
    page_count: int | None = None
    slide_count: int | None = None
    sheet_count: int | None = None
    ocr_pages: list[int] = Field(default_factory=list)
    ocr_confidence: float | None = Field(default=None, ge=0, le=1)


class NormalizedDocument(_Strict):
    format: DocumentFormat
    extractor_name: str
    extractor_version: str
    # Why this extractor suits this file, for the processing summary. No document text.
    extractor_reason: str = Field(default="", max_length=600)
    metadata: dict[str, str] = Field(default_factory=dict)
    elements: list[Element]
    warnings: list[ExtractionWarning] = Field(default_factory=list)
    stats: DocumentStats = Field(default_factory=DocumentStats)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if [e.index for e in self.elements] != list(range(len(self.elements))):
            raise ValueError("element indexes must be sequential")
        return self

    @property
    def char_count(self) -> int:
        return sum(len(e.text) for e in self.elements)


class ElementBuilder:
    """Collects elements in reading order and maintains the heading path."""

    def __init__(self) -> None:
        self.elements: list[Element] = []
        self._headings: list[tuple[int, str]] = []

    @property
    def heading_path(self) -> list[str]:
        return [text for _, text in self._headings]

    def reset_headings(self) -> None:
        self._headings.clear()

    def add(
        self,
        kind: ElementType,
        text: str,
        source: SourceLocation | None = None,
        *,
        table: TableData | None = None,
        ocr: bool = False,
    ) -> None:
        text = text.strip()
        if kind != ElementType.TABLE and not text:
            return
        location = (source or SourceLocation()).model_copy(
            update={"heading_path": self.heading_path}
        )
        self.elements.append(
            Element(
                index=len(self.elements),
                type=kind,
                text=text,
                source=location,
                table=table,
                ocr=ocr,
            )
        )

    def heading(
        self, text: str, level: int, source: SourceLocation | None = None, *, ocr: bool = False
    ) -> None:
        text = " ".join(text.split())
        if not text:
            return
        level = max(1, level)
        while self._headings and self._headings[-1][0] >= level:
            self._headings.pop()
        self._headings.append((level, text))
        # The heading's own path includes itself.
        location = (source or SourceLocation()).model_copy(
            update={"heading_path": self.heading_path}
        )
        self.elements.append(
            Element(
                index=len(self.elements),
                type=ElementType.HEADING,
                text=text,
                level=level,
                source=location,
                ocr=ocr,
            )
        )
