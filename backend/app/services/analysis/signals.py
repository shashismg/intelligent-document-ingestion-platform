"""Numbers that describe the structure of a document. They never contain document text,
so they can be stored, shown and logged."""

from pydantic import BaseModel, ConfigDict

from app.services.detection.formats import DocumentFormat
from app.services.extraction.models import ElementType, NormalizedDocument


class DocumentSignals(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    format: DocumentFormat
    element_count: int
    char_count: int
    page_count: int | None = None  # pages, slides or sheets
    chars_per_page: float | None = None
    heading_count: int = 0
    heading_depth: int = 0
    # Share of the text that stands below some heading.
    sectioned_ratio: float = 0
    table_count: int = 0
    table_ratio: float = 0
    list_item_count: int = 0
    ocr_ratio: float = 0
    ocr_confidence: float | None = None
    warning_count: int = 0


def analyze(doc: NormalizedDocument) -> DocumentSignals:
    chars = doc.char_count
    body = headings = sectioned = tables = ocr = 0
    for e in doc.elements:
        size = len(e.text)
        if e.ocr:
            ocr += size
        if e.type == ElementType.HEADING:
            headings += 1
            continue
        body += size
        if e.source.heading_path:
            sectioned += size
        if e.type == ElementType.TABLE:
            tables += size

    def ratio(part: int, whole: int) -> float:
        return round(part / whole, 3) if whole else 0.0

    stats = doc.stats
    pages = stats.page_count or stats.slide_count or stats.sheet_count
    return DocumentSignals(
        format=doc.format,
        element_count=len(doc.elements),
        char_count=chars,
        page_count=pages,
        chars_per_page=round(chars / pages, 1) if pages else None,
        heading_count=headings,
        heading_depth=len({e.level for e in doc.elements if e.level}),
        sectioned_ratio=ratio(sectioned, body),
        table_count=sum(1 for e in doc.elements if e.type == ElementType.TABLE),
        table_ratio=ratio(tables, body),
        list_item_count=sum(1 for e in doc.elements if e.type == ElementType.LIST_ITEM),
        ocr_ratio=ratio(ocr, chars),
        ocr_confidence=stats.ocr_confidence,
        warning_count=len(doc.warnings),
    )
