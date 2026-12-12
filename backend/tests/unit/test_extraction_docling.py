"""Docling adapter with the real models and real OCR. Skipped when they are missing."""

import os
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.services.detection.formats import DocumentFormat as F
from app.services.extraction.base import ExtractionSource
from app.services.ingestion.errors import ConfigurationError, PermanentError
from tests.fixtures import documents, files

MODELS = Path(
    os.environ.get("TEST_MODELS_DIR", Path(__file__).resolve().parents[2] / "models_cache")
)
pytestmark = [
    pytest.mark.docling,
    pytest.mark.skipif(
        not (MODELS / "docling").is_dir(),
        reason="models missing (run: python -m app.fetch_models)",
    ),
]


def extractor(**overrides: Any) -> Any:
    from app.services.extraction.docling_extractor import DoclingExtractor

    return DoclingExtractor(
        Settings(
            docling_artifacts_path=str(MODELS / "docling"),
            tessdata_path=str(MODELS / "tessdata"),
            **overrides,
        )
    )


@pytest.fixture(scope="module")
def shared() -> Any:
    return extractor()


def extract(ext: Any, fmt: F, data: bytes, tmp_path: Path) -> Any:
    path = tmp_path / f"f.{fmt.value}"
    path.write_bytes(data)
    return ext.extract(ExtractionSource(path, fmt))


def test_pdf_structure_table_and_pages(shared: Any, tmp_path: Path) -> None:
    doc = extract(shared, F.PDF, documents.report_pdf(), tmp_path)
    headings = [e.text for e in doc.elements if e.type == "heading"]
    assert headings == ["Annual Sales Report", "1. Regional results", "2. Outlook"]
    (table,) = [e for e in doc.elements if e.type == "table"]
    assert table.table.columns == ["Region", "Units", "Revenue"]
    assert table.table.rows[2] == ["West", "143", "57200"]
    assert table.source.page == 1 and table.source.bbox is not None
    outlook = doc.elements[-1]
    assert outlook.source.page == 2 and outlook.source.heading_path[-1] == "2. Outlook"
    assert doc.stats.page_count == 2 and doc.stats.ocr_pages == []
    assert doc.extractor_name == "docling" and doc.extractor_version


def test_scanned_pdf_goes_through_ocr(shared: Any, tmp_path: Path) -> None:
    doc = extract(shared, F.PDF, documents.scanned_pdf(), tmp_path)
    text = " ".join(e.text for e in doc.elements)
    assert "48213" in text and "standing desks" in text and "DELIVERY NOTE" in text
    assert all(e.ocr for e in doc.elements)
    assert doc.stats.ocr_pages == [1] and 0.5 < (doc.stats.ocr_confidence or 0) <= 1
    assert "OCR_USED" in [w.code for w in doc.warnings]


def test_scanned_pdf_without_ocr_is_an_explicit_error(tmp_path: Path) -> None:
    for ext in (extractor(ocr_enabled=False), extractor(ocr_languages="eng,xyz")):
        with pytest.raises(ConfigurationError) as exc:
            extract(ext, F.PDF, documents.scanned_pdf(), tmp_path)
        assert exc.value.code == "OCR_UNAVAILABLE"


def test_partly_scanned_pdf(shared: Any, tmp_path: Path) -> None:
    import pypdfium2 as pdfium

    combined = pdfium.PdfDocument.new()
    for data in (documents.report_pdf(), documents.scanned_pdf()):
        combined.import_pages(pdfium.PdfDocument(data))
    path = tmp_path / "mixed.pdf"
    combined.save(path)
    doc = shared.extract(ExtractionSource(path, F.PDF))
    assert doc.stats.ocr_pages == [3]
    assert {e.source.page for e in doc.elements if e.ocr} == {3}
    assert "Annual Sales Report" in doc.elements[0].text

    doc = extractor(ocr_enabled=False).extract(ExtractionSource(path, F.PDF))
    assert [(w.code, w.page) for w in doc.warnings][:1] == [("OCR_UNAVAILABLE", 3)]
    assert doc.stats.ocr_pages == []


def test_blank_scan_has_no_elements(shared: Any, tmp_path: Path) -> None:
    doc = extract(shared, F.PDF, documents.blank_pdf(), tmp_path)
    assert doc.elements == []
    assert "PAGE_WITHOUT_TEXT" in [w.code for w in doc.warnings]


def test_pdf_limits_and_damage(tmp_path: Path) -> None:
    for ext, data, code in (
        (extractor(max_pdf_pages=1), documents.report_pdf(), "LIMIT_EXCEEDED"),
        (extractor(max_ocr_pages=1), documents.scanned_pdf(pages=2), "LIMIT_EXCEEDED"),
        (extractor(), b"%PDF-1.4\ngarbage", "CORRUPT_FILE"),
    ):
        with pytest.raises(PermanentError) as exc:
            extract(ext, F.PDF, data, tmp_path)
        assert exc.value.code == code


def test_password_protected_pdf(tmp_path: Path) -> None:
    from reportlab.pdfgen import canvas

    path = tmp_path / "locked.pdf"
    pdf = canvas.Canvas(str(path), encrypt="secret")
    pdf.drawString(72, 700, "hidden")
    pdf.save()
    with pytest.raises(PermanentError) as exc:
        extractor().extract(ExtractionSource(path, F.PDF))
    assert exc.value.code == "ENCRYPTED_DOCUMENT"


def test_docx_structure(shared: Any, tmp_path: Path) -> None:
    doc = extract(shared, F.DOCX, documents.policy_docx(), tmp_path)
    assert [(e.level, e.text) for e in doc.elements if e.type == "heading"] == [
        (1, "Travel Policy"),
        (2, "Booking"),
        (3, "Hotels"),
        (2, "Expense limits"),
    ]
    items = [e for e in doc.elements if e.type == "list_item"]
    assert [e.text for e in items] == ["Breakfast is included", "Free cancellation"]
    assert items[0].source.heading_path == ["Travel Policy", "Booking", "Hotels"]
    (table,) = [e for e in doc.elements if e.type == "table"]
    assert table.text == (
        "Category: Meals | Daily limit: 60\nCategory: Local transport | Daily limit: 40"
    )
    assert [w.code for w in doc.warnings] == ["IMAGES_SKIPPED"]


def test_pptx_slides_notes_and_tables(shared: Any, tmp_path: Path) -> None:
    doc = extract(shared, F.PPTX, documents.kickoff_pptx(), tmp_path)
    assert doc.stats.slide_count == 4
    assert [(e.source.slide, e.text) for e in doc.elements if e.type == "heading"] == [
        (1, "Project Kickoff"),
        (2, "Goals"),
        (3, "Timeline"),
    ]
    (notes,) = [e for e in doc.elements if e.type == "slide_notes"]
    assert notes.source.slide == 2 and "accessibility audit" in notes.text
    (table,) = [e for e in doc.elements if e.type == "table"]
    assert table.source.slide == 3 and table.table.rows[0] == ["Design", "March"]
    assert table.source.heading_path == ["Timeline"]


@pytest.mark.parametrize("kind", ["docx", "pptx"])
def test_office_shell_without_content_is_rejected(shared: Any, tmp_path: Path, kind: str) -> None:
    with pytest.raises(PermanentError) as exc:
        extract(shared, F(kind), files.ooxml_bytes(kind), tmp_path)
    assert exc.value.code == "EXTRACTION_FAILED"


def test_two_column_scan_loses_no_lines_and_survives_rotation(shared: Any, tmp_path: Path) -> None:
    import io

    from PIL import Image, ImageDraw, ImageFont

    left = [
        "The harbour museum opened", "its new gallery in spring.", "Visitors can see wooden",
        "boats and old sea charts.", "Guided tours start daily", "at ten in the morning.",
    ]  # fmt: skip
    right = [
        "Tickets are sold at the", "main gate near the river.", "Children under twelve",
        "enter without a charge.", "The cafe serves warm soup", "and fresh bread all day.",
    ]  # fmt: skip
    page = Image.new("RGB", (1275, 1650), "white")
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(30)
    for i, (a, b) in enumerate(zip(left, right, strict=True)):
        draw.text((110, 200 + i * 44), a, font=font, fill="black")
        draw.text((700, 200 + i * 44), b, font=font, fill="black")
    for angle in (0, 180):
        buf = io.BytesIO()
        page.rotate(angle).save(buf, "PDF", resolution=150)
        doc = extract(shared, F.PDF, buf.getvalue(), tmp_path)
        text = " ".join(" ".join(e.text.split()) for e in doc.elements)
        assert " ".join(left) in text and " ".join(right) in text, (angle, text)
