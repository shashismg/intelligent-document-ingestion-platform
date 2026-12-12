"""Tesseract OCR for Docling, reading each region in one pass.

Docling's own adapter finds the text lines, then recognises every line again from a tight
crop. On such crops Tesseract often returns nothing or misreads letters, and the line is
lost without a warning. Here the lines come from one recognition of the whole region.
"""

import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from docling.datamodel.base_models import Page
from docling.datamodel.document import ConversionResult
from docling.datamodel.pipeline_options import TesseractOcrOptions
from docling.models.stages.ocr.tesseract_ocr_model import TesseractOcrModel
from docling.models.stages.ocr.tesseract_utils import parse_tesseract_orientation
from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline
from docling.utils.orientation import ocr_box_to_bounding_rectangle
from docling.utils.profiling import TimeRecorder
from docling_core.types.doc.base import BoundingBox, CoordOrigin
from docling_core.types.doc.page import TextCell

logger = logging.getLogger(__name__)


class WholeRegionTesseractModel(TesseractOcrModel):
    def __call__(self, conv_res: ConversionResult, page_batch: Iterable[Page]) -> Iterable[Page]:
        for page in page_batch:
            if self.enabled and page._backend is not None and page._backend.is_valid():
                with self._readers_lock, TimeRecorder(conv_res, "ocr"):
                    cells: list[TextCell] = []
                    for rect in self.get_ocr_rects(page):
                        if rect.area() > 0:
                            cells.extend(self._read(page, rect, len(cells)))
                    self.post_process_cells(cells, page, conv_res)
            yield page

    def _read(self, page: Page, rect: BoundingBox, first_index: int) -> list[TextCell]:
        import tesserocr

        reader: Any = self._reader
        osd_reader: Any = self._osd_reader
        backend: Any = page._backend
        image = backend.get_page_image(scale=self.scale, cropbox=rect)
        osd_reader.SetImage(image)
        osd = osd_reader.DetectOrientationScript()  # None when there is too little text
        orientation = parse_tesseract_orientation(osd["orient_deg"]) if osd else 0
        if orientation:
            image = image.rotate(-orientation, expand=True)
        reader.SetImage(image)
        if not reader.Recognize():
            logger.warning("ocr failed on a page", extra={"fields": {"page": page.page_no}})
            return []
        line = tesserocr.RIL.TEXTLINE
        cells: list[TextCell] = []
        iterator = reader.GetIterator()
        if iterator is None:  # blank page
            return cells
        for item in tesserocr.iterate_level(iterator, line):
            box = item.BoundingBox(line)
            if box is None:
                continue
            text = item.GetUTF8Text(line).strip()
            if not text:
                continue
            left, top, right, bottom = box
            cells.append(
                TextCell(
                    index=first_index + len(cells),
                    text=text,
                    orig=text,
                    from_ocr=True,
                    confidence=item.Confidence(line) / 100.0,
                    rect=ocr_box_to_bounding_rectangle(
                        BoundingBox(
                            l=left, t=top, r=right, b=bottom, coord_origin=CoordOrigin.TOPLEFT
                        ),
                        original_offset=rect,
                        scale=self.scale,
                        orientation=orientation,
                        im_size=image.size,
                    ),
                )
            )
        return cells


class OcrPdfPipeline(StandardPdfPipeline):
    """Docling's PDF pipeline with the OCR step replaced."""

    def _make_ocr_model(self, art_path: Path | None) -> Any:
        options = self.pipeline_options.ocr_options
        if not isinstance(options, TesseractOcrOptions):
            raise TypeError("this pipeline only supports Tesseract")
        return WholeRegionTesseractModel(
            enabled=self.pipeline_options.do_ocr,
            artifacts_path=art_path,
            options=options,
            accelerator_options=self.pipeline_options.accelerator_options,
        )
