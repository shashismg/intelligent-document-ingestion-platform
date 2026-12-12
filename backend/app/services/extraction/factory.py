"""Registers the available extractors. Add a format here, not in the pipeline."""

from app.core.config import Settings
from app.services.detection.formats import DocumentFormat as F
from app.services.extraction.base import Extractor, ExtractorRegistry


def build_registry(settings: Settings) -> ExtractorRegistry:
    def docling() -> Extractor:
        from app.services.extraction.docling_extractor import DoclingExtractor

        return DoclingExtractor(settings)

    def spreadsheet() -> Extractor:
        from app.services.extraction.spreadsheet import SpreadsheetExtractor

        return SpreadsheetExtractor(settings.max_table_cells, settings.xlsx_include_hidden_sheets)

    def csv_() -> Extractor:
        from app.services.extraction.text import CsvExtractor

        return CsvExtractor(settings.max_table_cells)

    def plain() -> Extractor:
        from app.services.extraction.text import PlainTextExtractor

        return PlainTextExtractor()

    def markdown() -> Extractor:
        from app.services.extraction.text import MarkdownExtractor

        return MarkdownExtractor()

    registry = ExtractorRegistry()
    registry.register(docling, F.PDF, F.DOCX, F.PPTX)
    registry.register(spreadsheet, F.XLSX)
    registry.register(csv_, F.CSV)
    registry.register(plain, F.TXT)
    registry.register(markdown, F.MARKDOWN)
    return registry
