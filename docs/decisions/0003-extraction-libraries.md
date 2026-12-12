# ADR-0003: Docling as primary parser, lightweight adapters for tabular and plain text

**Status:** Accepted — 2026-12-11 (chosen by project owner over the lightweight-only option)

## Context
CLAUDE.md and the PRD name Docling as the preferred unified parser. Docling gives layout analysis, reading order, heading detection, structured tables (TableFormer) and integrated OCR, with page/bbox provenance. Its cost is PyTorch plus layout/table models: a large worker image, model downloads, and slower CPU processing. PyMuPDF was ruled out for licensing (AGPL-3.0).

## Decision
- **Docling** adapters for **PDF (text and scanned), DOCX and PPTX**. The `DoclingDocument` is mapped to our `NormalizedDocument`: section headers → `heading` (with a computed heading path), text/list items → `paragraph`/`list_item`, tables → `table` with structured cells, pictures → warnings (or OCR text), provenance → page/slide + bbox.
- **OCR path:** a cheap pre-check (pypdfium2 text chars per page, pypdfium2 is already a Docling dependency) decides per page whether it is scanned, and selects no OCR, OCR of image regions, or full-page OCR. The OCR engine is **Tesseract through the `tesserocr` binding** (see the revision below), configured through `OCR_ENABLED` and `OCR_LANGUAGES`. If OCR is required and unavailable, the result is `OCR_UNAVAILABLE`, never silent empty text.
- **XLSX:** `openpyxl` read-only, `data_only=True` (formulas never evaluated), because we need explicit sheet/row-range control and limits for row-aware chunking. **CSV / TXT / Markdown:** standard library (with a small Markdown heading parser). They need no ML models.
- Worker image: CPU-only PyTorch wheels; Docling models pre-downloaded at image build into a fixed artifacts path (`DOCLING_ARTIFACTS_PATH`), so workers never download models at runtime. Converters are created once per worker process and reused.
- The API image does **not** install Docling or Torch. The `worker` dependency group is separate.
- Limits: `max_num_pages` and `max_file_size` on Docling conversion, plus Celery soft/hard time limits.

## Consequences
- Better structure and table fidelity than lightweight parsers, at the cost of a large worker image (~2–3 GB) and slower first-run setup.
- Docling extraction tests are slower; they are marked `docling` and run in a separate pytest selection.
- Docling version and model versions are pinned and recorded as `extractor_version`.

## Revision — 2026-12-12 (implementation)
- **`tesserocr` instead of the Tesseract command line.** The wheels bundle Tesseract, so the worker needs no system package and host development works the same way. Besides the configured languages, Tesseract needs `osd.traineddata` (orientation detection).
- **Own OCR step inside Docling's PDF pipeline** (`app/services/extraction/ocr.py`). Docling's Tesseract adapter finds the lines of a page and then recognises each line again from a tight crop. On our synthetic scan this silently lost the title and misread a word; on a two-column page about a quarter of the lines came back empty. Our subclass takes the lines from one recognition of the whole region. It overrides `StandardPdfPipeline._make_ocr_model`, a non-public method, so a Docling upgrade must pass `test_extraction_docling.py`.
- **Models** are downloaded by `python -m app.fetch_models` (host) or at image build (worker). Linux uses CPU-only PyTorch wheels.
