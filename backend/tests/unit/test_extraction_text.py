"""Registry, normalized model, and the text, CSV and XLSX extractors."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.detection.formats import DocumentFormat as F
from app.services.extraction.base import ExtractionSource, ExtractorRegistry
from app.services.extraction.factory import build_registry
from app.services.extraction.models import (
    Element,
    ElementType,
    NormalizedDocument,
    SourceLocation,
    TableData,
)
from app.services.extraction.spreadsheet import SpreadsheetExtractor
from app.services.extraction.text import CsvExtractor, MarkdownExtractor, PlainTextExtractor
from app.services.ingestion.errors import PermanentError
from tests.fixtures import documents


def extract(extractor: Any, fmt: F, data: bytes, tmp_path: Path, **details: Any) -> Any:
    path = tmp_path / "f"
    path.write_bytes(data)
    return extractor.extract(ExtractionSource(path, fmt, details))


def shape(doc: NormalizedDocument) -> list[tuple[str, str]]:
    return [(e.type.value, e.text) for e in doc.elements]


# --- registry and model ------------------------------------------------------------


def test_every_supported_format_has_an_extractor() -> None:
    assert build_registry(Settings()).formats == frozenset(F)


def test_registry_routes_lazily_and_shares_instances() -> None:
    built: list[str] = []

    def factory() -> Any:
        built.append("x")
        return PlainTextExtractor()

    registry = ExtractorRegistry()
    registry.register(factory, F.TXT, F.CSV)
    assert built == []
    assert registry.get(F.TXT) is registry.get(F.CSV)
    assert built == ["x"]
    with pytest.raises(PermanentError) as exc:
        registry.get(F.PDF)
    assert exc.value.code == "UNSUPPORTED_FORMAT"
    with pytest.raises(ValueError, match="already registered"):
        registry.register(factory, F.TXT)


@pytest.mark.parametrize(
    "build",
    [
        lambda: TableData(columns=["a"], rows=[["1", "2"]]),
        lambda: SourceLocation(row_start=5, row_end=4),
        lambda: SourceLocation(page=0),
        lambda: Element(index=0, type=ElementType.TABLE, text="x", source=SourceLocation()),
        lambda: Element(index=0, type=ElementType.PARAGRAPH, text=" ", source=SourceLocation()),
        lambda: NormalizedDocument(
            format=F.TXT,
            extractor_name="x",
            extractor_version="1",
            elements=[
                Element(index=1, type=ElementType.PARAGRAPH, text="x", source=SourceLocation())
            ],
        ),
    ],
)
def test_invalid_normalized_output_is_rejected(build: Any) -> None:
    with pytest.raises(ValidationError):
        build()


# --- plain text --------------------------------------------------------------------


def test_plain_text_paragraphs_keep_line_numbers(tmp_path: Path) -> None:
    doc = extract(PlainTextExtractor(), F.TXT, b"One\ntwo\n\n\nThree\n", tmp_path)
    assert shape(doc) == [("paragraph", "One\ntwo"), ("paragraph", "Three")]
    assert [(e.source.row_start, e.source.row_end) for e in doc.elements] == [(1, 2), (5, 5)]


@pytest.mark.parametrize(
    "encoding,codec", [("utf-8", "utf-8-sig"), ("cp1252", "cp1252"), ("utf-16", "utf-16")]
)
def test_encodings(tmp_path: Path, encoding: str, codec: str) -> None:
    doc = extract(PlainTextExtractor(), F.TXT, "café".encode(codec), tmp_path, encoding=encoding)
    assert doc.elements[0].text == "café"


def test_mixed_encoding_is_rejected_not_garbled(tmp_path: Path) -> None:
    with pytest.raises(PermanentError) as exc:
        extract(PlainTextExtractor(), F.TXT, "ok é".encode() + b"\xe9 bad", tmp_path)
    assert exc.value.code == "TEXT_ENCODING_UNSUPPORTED"


# --- markdown ----------------------------------------------------------------------

MARKDOWN = b"""# Guide

Intro text
on two lines.

## Setup ##

- first item
  continued
- second item

```python
# not a heading
x = 1
```

| Name | Qty |
|------|----:|
| Lamp | 3 |
| Desk |

Other title
===========

Last.
"""


def test_markdown_structure(tmp_path: Path) -> None:
    doc = extract(MarkdownExtractor(), F.MARKDOWN, MARKDOWN, tmp_path)
    assert shape(doc) == [
        ("heading", "Guide"),
        ("paragraph", "Intro text\non two lines."),
        ("heading", "Setup"),
        ("list_item", "first item continued"),
        ("list_item", "second item"),
        ("code", "# not a heading\nx = 1"),
        ("table", "Name: Lamp | Qty: 3\nName: Desk"),
        ("heading", "Other title"),
        ("paragraph", "Last."),
    ]
    assert doc.elements[3].source.heading_path == ["Guide", "Setup"]
    assert doc.elements[8].source.heading_path == ["Other title"]
    table = doc.elements[6]
    assert table.table.columns == ["Name", "Qty"] and table.table.rows == [
        ["Lamp", "3"],
        ["Desk", ""],
    ]
    assert (table.source.row_start, table.table.first_data_row) == (17, 19)


def test_markdown_horizontal_rules_are_not_text(tmp_path: Path) -> None:
    data = b"One\n\n---\n\nTwo\n* * *\n___\n- item\n\nTitle\n---\n"
    doc = extract(MarkdownExtractor(), F.MARKDOWN, data, tmp_path)
    assert shape(doc) == [
        ("paragraph", "One"),
        ("paragraph", "Two"),
        ("list_item", "item"),
        ("heading", "Title"),
    ]


@pytest.mark.parametrize(
    "line",
    [b"|" + b" " * 300_000 + b"x", b"# " + b" #" * 150_000 + b"x", b"-" * 300_000 + b"x"],
)
def test_hostile_markdown_lines_are_fast(tmp_path: Path, line: bytes) -> None:
    import time

    start = time.perf_counter()
    extract(MarkdownExtractor(), F.MARKDOWN, b"a | b\n" + line + b"\n", tmp_path)
    assert time.perf_counter() - start < 2


# --- csv ---------------------------------------------------------------------------


def test_csv_rows_keep_column_names(tmp_path: Path) -> None:
    doc = extract(
        CsvExtractor(100),
        F.CSV,
        b'sku;name\nA1;"Desk; large"\n\nA2;Lamp\n',
        tmp_path,
        csv_delimiter=";",
    )
    (table,) = doc.elements
    assert table.text == "sku: A1 | name: Desk; large\nsku: A2 | name: Lamp"
    assert table.table.columns == ["sku", "name"]
    assert (table.source.row_start, table.source.row_end) == (1, 4)
    assert doc.warnings == []


def test_csv_without_header(tmp_path: Path) -> None:
    doc = extract(CsvExtractor(100), F.CSV, b"1,2\n3,4\n", tmp_path)
    assert doc.elements[0].table.columns == []
    assert doc.elements[0].table.rows == [["1", "2"], ["3", "4"]]
    assert [w.code for w in doc.warnings] == ["NO_HEADER_ROW"]


def test_csv_limit(tmp_path: Path) -> None:
    with pytest.raises(PermanentError) as exc:
        extract(CsvExtractor(5), F.CSV, b"a,b\n1,2\n3,4\n", tmp_path)
    assert exc.value.code == "LIMIT_EXCEEDED"


# --- xlsx --------------------------------------------------------------------------


def test_xlsx_regions_titles_and_row_numbers(tmp_path: Path) -> None:
    doc = extract(SpreadsheetExtractor(10_000), F.XLSX, documents.budget_xlsx(), tmp_path)
    budget = [e for e in doc.elements if e.source.sheet == "Budget"]
    assert [(e.type.value, e.source.row_start, e.source.row_end) for e in budget] == [
        ("paragraph", 1, 1),
        ("table", 3, 6),
        ("table", 8, 9),
    ]
    assert budget[1].table.columns == ["Department", "Planned", "Actual"]
    assert budget[1].table.first_data_row == 4
    assert "Department: Support | Planned: 45000 | Actual: 46250.5" in budget[1].text
    assert budget[2].table.rows == [["Finance team", "2026-01-15"]]
    headcount = next(e for e in doc.elements if e.source.sheet == "Headcount")
    assert len(headcount.table.rows) == 40


def test_xlsx_reports_what_it_skipped(tmp_path: Path) -> None:
    data = documents.budget_xlsx()
    doc = extract(SpreadsheetExtractor(10_000), F.XLSX, data, tmp_path)
    assert {(w.code, w.sheet) for w in doc.warnings} == {
        ("EMPTY_SHEET", "Empty"),
        ("HIDDEN_SHEET_SKIPPED", "Internal"),
        ("FORMULA_WITHOUT_VALUE", "Formulas"),
        ("CHARTS_SKIPPED", None),
    }
    assert "margin" not in " ".join(e.text for e in doc.elements)
    doc = extract(SpreadsheetExtractor(10_000, include_hidden=True), F.XLSX, data, tmp_path)
    assert "margin" in " ".join(e.text for e in doc.elements)


def test_xlsx_limits_and_corruption(tmp_path: Path) -> None:
    with pytest.raises(PermanentError) as exc:
        extract(SpreadsheetExtractor(20), F.XLSX, documents.budget_xlsx(), tmp_path)
    assert exc.value.code == "LIMIT_EXCEEDED"
    with pytest.raises(PermanentError) as exc:
        extract(SpreadsheetExtractor(20), F.XLSX, b"PK\x03\x04junk", tmp_path)
    assert exc.value.code == "CORRUPT_FILE"
