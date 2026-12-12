"""Docling adapter for PDF (text and scanned), DOCX and PPTX (ADR-0003).

Imports of Docling and Torch stay inside this module, and the registry loads it on first
use, so only workers that process these formats pay for them.
"""

import logging
import math
import zipfile
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from docling.datamodel.accelerator_options import AcceleratorOptions
from docling.datamodel.base_models import ConversionStatus, InputFormat
from docling.datamodel.pipeline_options import OcrMode, PdfPipelineOptions, TesseractOcrOptions
from docling.document_converter import (
    DocumentConverter,
    PdfFormatOption,
    PowerpointFormatOption,
    WordFormatOption,
)
from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline
from docling_core.types.doc.common.content_layer import ContentLayer
from docling_core.types.doc.labels import DocItemLabel

from app.core.config import Settings
from app.services.detection.formats import DocumentFormat
from app.services.extraction.base import ExtractionSource, limit_error
from app.services.extraction.models import (
    DocumentStats,
    ElementBuilder,
    ElementType,
    ExtractionWarning,
    NormalizedDocument,
    SourceLocation,
    TableData,
)
from app.services.extraction.ocr import OcrPdfPipeline
from app.services.extraction.tabular import cell_text, table_text
from app.services.ingestion.errors import ConfigurationError, PermanentError

logger = logging.getLogger(__name__)

_LAYERS = {ContentLayer.BODY, ContentLayer.NOTES}
_HEADINGS = {DocItemLabel.TITLE, DocItemLabel.SECTION_HEADER}
_KINDS = {
    DocItemLabel.LIST_ITEM: ElementType.LIST_ITEM,
    DocItemLabel.CODE: ElementType.CODE,
    DocItemLabel.CAPTION: ElementType.CAPTION,
}


@dataclass
class _PdfProfile:
    page_count: int
    scanned_pages: list[int] = field(default_factory=list)


def _reason(fmt: DocumentFormat, profile: _PdfProfile | None, *, ocr: bool) -> str:
    if fmt == DocumentFormat.DOCX:
        return (
            "This is a Word document. Docling reads its headings, lists and tables as "
            "structure, not just as running text."
        )
    if fmt == DocumentFormat.PPTX or profile is None:
        return (
            "This is a presentation. Docling keeps every slide separate, together with its "
            "title, tables and speaker notes."
        )
    layout = (
        "A PDF stores positions on a page, not structure. Docling's layout models recover "
        "headings, reading order and tables."
    )
    scanned, total = len(profile.scanned_pages), profile.page_count
    if scanned == 0:
        return f"{layout} Every page has usable text, so text recognition (OCR) was not needed."
    if not ocr:
        return f"{layout} {scanned} of {total} pages are scans, but OCR was not available for them."
    if scanned == total:
        return f"{layout} All pages are scanned images, so the text was read with Tesseract OCR."
    return (
        f"{layout} {scanned} of {total} pages are scanned images and were read with Tesseract "
        "OCR. The other pages already contain text."
    )


class DoclingExtractor:
    name = "docling"
    version = version("docling")

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._converters: dict[str, DocumentConverter] = {}
        self._ocr_ready: bool | None = None

    # --- public ---------------------------------------------------------------------

    def extract(self, source: ExtractionSource) -> NormalizedDocument:
        warnings: list[ExtractionWarning] = []
        if source.format == DocumentFormat.PDF:
            profile = self._profile_pdf(source.path)
            mode = self._pdf_mode(profile, warnings)
            result = self._convert(self._converter(mode), source.path)
            return self._normalize(source, result, warnings, profile)
        result = self._convert(self._converter("office"), source.path)
        return self._normalize(source, result, warnings, None)

    def ocr_available(self) -> bool:
        """OCR needs every configured language plus ``osd`` (orientation detection)."""
        if not self.settings.ocr_enabled:
            return False
        if self._ocr_ready is None:
            try:
                import tesserocr

                _, installed = tesserocr.get_languages(*self._tessdata_args())
                needed = {*self.settings.ocr_language_list, "osd"}
                missing = sorted(needed - set(installed))
                if missing:
                    logger.error(
                        "OCR language data missing", extra={"fields": {"missing": missing}}
                    )
                self._ocr_ready = not missing
            except (ImportError, RuntimeError):
                logger.error("OCR engine could not be loaded")
                self._ocr_ready = False
        return self._ocr_ready

    # --- PDF profile and OCR routing --------------------------------------------------

    def _profile_pdf(self, path: Path) -> _PdfProfile:
        """Cheap look at every page: is there a text layer, and is there an image?"""
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as exc:
            if pdfium_c.FPDF_GetLastError() == pdfium_c.FPDF_ERR_PASSWORD:
                raise PermanentError("ENCRYPTED_DOCUMENT") from exc
            raise PermanentError("CORRUPT_FILE") from exc
        try:
            count = len(pdf)
            if count == 0:
                raise PermanentError("CORRUPT_FILE")
            if count > self.settings.max_pdf_pages:
                raise limit_error("pages", count, self.settings.max_pdf_pages)
            profile = _PdfProfile(page_count=count)
            for index in range(count):
                page = pdf[index]
                text_page = page.get_textpage()
                chars = len("".join(text_page.get_text_bounded().split()))
                if chars < self.settings.ocr_min_chars_per_page and any(
                    page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=5)
                ):
                    profile.scanned_pages.append(index + 1)
                text_page.close()
                page.close()
            return profile
        except pdfium.PdfiumError as exc:
            raise PermanentError("CORRUPT_FILE") from exc
        finally:
            pdf.close()

    def _pdf_mode(self, profile: _PdfProfile, warnings: list[ExtractionWarning]) -> str:
        scanned = len(profile.scanned_pages)
        if scanned == 0:
            return "pdf-text"
        if not self.ocr_available():
            if scanned == profile.page_count:
                raise ConfigurationError("OCR_UNAVAILABLE")
            warnings.extend(
                ExtractionWarning(
                    code="OCR_UNAVAILABLE",
                    message="The page is scanned and was not read, because OCR is unavailable.",
                    page=page,
                )
                for page in profile.scanned_pages
            )
            return "pdf-text"
        if scanned > self.settings.max_ocr_pages:
            raise limit_error("scanned pages", scanned, self.settings.max_ocr_pages)
        warnings.append(
            ExtractionWarning(
                code="OCR_USED",
                message=f"Text on {scanned} scanned page(s) was recognised with OCR and may "
                "contain errors.",
            )
        )
        return "pdf-ocr-full" if scanned == profile.page_count else "pdf-ocr-mixed"

    # --- Docling ----------------------------------------------------------------------

    def _tessdata_args(self) -> list[str]:
        path = self.settings.tessdata_path
        return [f"{Path(path).resolve()}/"] if path else []  # tesserocr needs the slash

    def _converter(self, mode: str) -> DocumentConverter:
        """One converter per mode and process; building one loads the models."""
        if mode in self._converters:
            return self._converters[mode]
        if mode == "office":
            converter = DocumentConverter(
                allowed_formats=[InputFormat.DOCX, InputFormat.PPTX],
                format_options={
                    InputFormat.DOCX: WordFormatOption(),
                    InputFormat.PPTX: PowerpointFormatOption(),
                },
            )
        else:
            options = PdfPipelineOptions(
                artifacts_path=self.settings.docling_artifacts_path,
                do_ocr=mode != "pdf-text",
                do_table_structure=True,
                enable_remote_services=False,
                allow_external_plugins=False,
                accelerator_options=AcceleratorOptions(
                    num_threads=self.settings.docling_num_threads, device="cpu"
                ),
            )
            if options.do_ocr:
                options.ocr_options = TesseractOcrOptions(
                    lang=self.settings.ocr_language_list,
                    path=next(iter(self._tessdata_args()), None),
                    mode=OcrMode.FULL_PAGE if mode == "pdf-ocr-full" else OcrMode.DEFAULT,
                )
            converter = DocumentConverter(
                allowed_formats=[InputFormat.PDF],
                format_options={
                    InputFormat.PDF: PdfFormatOption(
                        pipeline_options=options,
                        pipeline_cls=OcrPdfPipeline if options.do_ocr else StandardPdfPipeline,
                    )
                },
            )
        self._converters[mode] = converter
        return converter

    def _convert(self, converter: DocumentConverter, path: Path) -> Any:
        result = converter.convert(
            path,
            raises_on_error=False,
            max_zip_member_size=self.settings.zip_max_uncompressed_bytes,
            max_zip_expanded_size=self.settings.zip_max_uncompressed_bytes,
            max_zip_member_count=self.settings.zip_max_entries,
        )
        if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
            # Error messages may quote the document; log where it failed, not what it said.
            logger.warning(
                "docling conversion failed",
                extra={"fields": {"modules": [e.module_name for e in result.errors][:5]}},
            )
            raise PermanentError("EXTRACTION_FAILED")
        return result

    # --- mapping ----------------------------------------------------------------------

    def _normalize(
        self,
        source: ExtractionSource,
        result: Any,
        warnings: list[ExtractionWarning],
        profile: _PdfProfile | None,
    ) -> NormalizedDocument:
        doc = result.document
        is_slides = source.format == DocumentFormat.PPTX
        scanned = set(profile.scanned_pages) if profile else set()
        if result.status == ConversionStatus.PARTIAL_SUCCESS:
            pages = sorted({e.page_no for e in result.errors if e.page_no}) or [None]
            warnings.extend(
                ExtractionWarning(
                    code="PAGE_FAILED", message="Part of the document could not be read.", page=page
                )
                for page in pages
            )

        builder = ElementBuilder()
        pictures = 0
        current_slide: int | None = None
        for item, _ in doc.iterate_items(included_content_layers=_LAYERS):
            location = self._location(item, doc, is_slides)
            if is_slides and location.slide != current_slide:
                builder.reset_headings()  # every slide stands alone
                current_slide = location.slide
            ocr = location.page in scanned
            label = item.label
            if label == DocItemLabel.PICTURE:
                pictures += 1
            elif label in (DocItemLabel.TABLE, DocItemLabel.DOCUMENT_INDEX):
                self._table(builder, item, location, ocr)
            elif label in _HEADINGS:
                # A title sits above all sections: title = 1, section level n = n + 1.
                level = 1 if label == DocItemLabel.TITLE else int(getattr(item, "level", 1)) + 1
                builder.heading(item.text, level, location, ocr=ocr)
            elif text := getattr(item, "text", ""):
                if item.content_layer == ContentLayer.NOTES:
                    kind = ElementType.SLIDE_NOTES
                elif ocr:
                    kind = ElementType.OCR_TEXT
                else:
                    kind = _KINDS.get(label, ElementType.PARAGRAPH)
                builder.add(kind, text, location, ocr=ocr)

        # A scanned page is itself one picture; only report figures beyond that.
        pictures -= min(pictures, len(scanned))
        if pictures:
            warnings.append(
                ExtractionWarning(
                    code="IMAGES_SKIPPED", message=f"{pictures} images were not indexed."
                )
            )
        if source.format != DocumentFormat.PDF:
            self._embedded(source.path, warnings)

        pages_with_text = {e.source.page for e in builder.elements}
        if profile:
            warnings.extend(
                ExtractionWarning(
                    code="PAGE_WITHOUT_TEXT", message="No text was found on this page.", page=page
                )
                for page in range(1, profile.page_count + 1)
                if page not in pages_with_text
            )
        confidence = self._ocr_confidence(result, scanned)
        if confidence is not None and confidence < self.settings.ocr_low_confidence:
            warnings.append(
                ExtractionWarning(
                    code="OCR_LOW_CONFIDENCE",
                    message="Text recognition was uncertain. Check the result.",
                )
            )
        used_ocr = scanned and not any(w.code == "OCR_UNAVAILABLE" for w in warnings)
        return NormalizedDocument(
            format=source.format,
            extractor_name=self.name,
            extractor_version=self.version,
            extractor_reason=_reason(source.format, profile, ocr=bool(used_ocr)),
            elements=builder.elements,
            warnings=warnings,
            stats=DocumentStats(
                page_count=profile.page_count if profile else None,
                slide_count=len(doc.pages) if is_slides else None,
                ocr_pages=sorted(scanned) if used_ocr else [],
                ocr_confidence=confidence,
            ),
        )

    @staticmethod
    def _location(item: Any, doc: Any, is_slides: bool) -> SourceLocation:
        prov = item.prov[0] if getattr(item, "prov", None) else None
        if prov is None or not prov.page_no:
            return SourceLocation()
        page = doc.pages.get(prov.page_no)
        bbox = None
        if page is not None and page.size is not None:
            box = prov.bbox.to_top_left_origin(page.size.height)
            bbox = (round(box.l, 1), round(box.t, 1), round(box.r, 1), round(box.b, 1))
        if is_slides:
            return SourceLocation(slide=prov.page_no, bbox=bbox)
        return SourceLocation(page=prov.page_no, bbox=bbox)

    @staticmethod
    def _table(builder: ElementBuilder, item: Any, location: SourceLocation, ocr: bool) -> None:
        grid = item.data.grid
        if not grid:
            return
        rows = [[cell_text(cell.text) for cell in row] for row in grid]
        header_rows = 0
        for row in grid:
            if not all(cell.column_header for cell in row):
                break
            header_rows += 1
        if header_rows == len(rows):  # a table of only headers is really data
            header_rows = 0
        columns: list[str] = []
        if header_rows:
            # Stacked headers ("2025" over "Q1") become "2025 Q1"; merged cells repeat.
            columns = [
                " ".join(dict.fromkeys(filter(None, parts)))
                for parts in zip(*rows[:header_rows], strict=True)
            ]
        data = [row for row in rows[header_rows:] if any(row)]
        if not data:
            return
        builder.add(
            ElementType.TABLE,
            table_text(columns, data),
            location,
            table=TableData(columns=columns, rows=data),
            ocr=ocr,
        )

    @staticmethod
    def _embedded(path: Path, warnings: list[ExtractionWarning]) -> None:
        with zipfile.ZipFile(path) as zf:
            names = zf.namelist()
        for part, code, what in (
            ("/charts/chart", "CHARTS_SKIPPED", "charts"),
            ("/embeddings/", "EMBEDDED_FILES_SKIPPED", "embedded files"),
        ):
            count = sum(1 for n in names if part in n and not n.endswith(".rels"))
            if count:
                warnings.append(
                    ExtractionWarning(code=code, message=f"{count} {what} were not indexed.")
                )

    @staticmethod
    def _ocr_confidence(result: Any, scanned: set[int]) -> float | None:
        scores = [
            float(page.ocr_score)
            for number, page in result.confidence.pages.items()
            if number in scanned and not math.isnan(page.ocr_score)
        ]
        return round(min(1.0, max(0.0, sum(scores) / len(scores))), 3) if scores else None
