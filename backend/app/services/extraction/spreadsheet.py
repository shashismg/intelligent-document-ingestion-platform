"""XLSX extractor. Read-only and values-only: formulas are never evaluated."""

import zipfile
from collections.abc import Iterator
from io import BytesIO
from typing import Any

import openpyxl
from openpyxl.utils.exceptions import InvalidFileException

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
from app.services.extraction.tabular import cell_text, looks_like_header, table_text
from app.services.ingestion.errors import PermanentError

# Sparse sheets pad gaps with empty cells. Bound the scan as well as the content.
_SCAN_FACTOR = 20


class SpreadsheetExtractor:
    name = "openpyxl"
    version = str(openpyxl.__version__)

    def __init__(self, max_cells: int, include_hidden: bool = False) -> None:
        self.max_cells = max_cells
        self.include_hidden = include_hidden

    def extract(self, source: ExtractionSource) -> NormalizedDocument:
        warnings: list[ExtractionWarning] = []
        builder = ElementBuilder()
        try:
            # Bytes, not a path: openpyxl would judge a path by its filename extension.
            data = source.path.read_bytes()
            values = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)
            formulas = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=False)
        except (InvalidFileException, zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
            raise PermanentError("CORRUPT_FILE") from exc
        try:
            self._used = self._scanned = 0
            for sheet in values.worksheets:
                if sheet.sheet_state != "visible" and not self.include_hidden:
                    warnings.append(
                        ExtractionWarning(
                            code="HIDDEN_SHEET_SKIPPED",
                            message="A hidden sheet was not indexed.",
                            sheet=sheet.title,
                        )
                    )
                    continue
                self._sheet(builder, warnings, sheet, formulas[sheet.title])
            self._unsupported(source, warnings)
            return NormalizedDocument(
                format=DocumentFormat.XLSX,
                extractor_name=self.name,
                extractor_version=self.version,
                extractor_reason="This is an Excel workbook. openpyxl reads its cells directly, "
                "so sheet names, row numbers and column headers are exact. It only reads saved "
                "values and never runs formulas or macros.",
                elements=builder.elements,
                warnings=warnings,
                stats=DocumentStats(sheet_count=len(values.worksheets)),
            )
        finally:
            values.close()
            formulas.close()

    def _rows(self, sheet: Any, formula_sheet: Any) -> Iterator[tuple[int, list[str], int]]:
        """Yield (row number, cell texts, number of formulas without a saved result)."""
        # The declared dimensions come from the file and cannot be trusted.
        sheet.reset_dimensions()
        formula_sheet.reset_dimensions()
        pairs = zip(
            sheet.iter_rows(values_only=True),
            formula_sheet.iter_rows(values_only=True),
            strict=False,
        )
        for number, (row, formula_row) in enumerate(pairs, start=1):
            texts = [cell_text(v) for v in row]
            self._scanned += len(texts) + 1
            self._used += sum(1 for t in texts if t)
            if self._used > self.max_cells or self._scanned > self.max_cells * _SCAN_FACTOR:
                raise limit_error("or more cells", self.max_cells + 1, self.max_cells)
            missing = sum(
                1
                for value, formula in zip(row, formula_row, strict=False)
                if value is None and formula is not None
            )
            yield number, texts, missing

    def _sheet(
        self,
        builder: ElementBuilder,
        warnings: list[ExtractionWarning],
        sheet: Any,
        formula_sheet: Any,
    ) -> None:
        builder.reset_headings()
        region: list[tuple[int, list[str]]] = []
        found = False
        uncalculated = 0
        for number, texts, missing in self._rows(sheet, formula_sheet):
            uncalculated += missing
            if any(texts):
                region.append((number, texts))
                found = True
            elif region:  # a blank row separates tables on one sheet
                self._region(builder, sheet.title, region)
                region = []
        if region:
            self._region(builder, sheet.title, region)
        if uncalculated:
            warnings.append(
                ExtractionWarning(
                    code="FORMULA_WITHOUT_VALUE",
                    message=f"{uncalculated} formula cells have no saved result and were left "
                    "empty. Open and save the workbook in a spreadsheet program to store them.",
                    sheet=sheet.title,
                )
            )
        if not found:
            warnings.append(
                ExtractionWarning(
                    code="EMPTY_SHEET", message="The sheet has no data.", sheet=sheet.title
                )
            )

    def _region(
        self, builder: ElementBuilder, sheet: str, region: list[tuple[int, list[str]]]
    ) -> None:
        first = min(i for _, r in region for i, t in enumerate(r) if t)
        last = max(i for _, r in region for i, t in enumerate(r) if t)
        width = last - first + 1
        rows = [(r + [""] * (last + 1 - len(r)))[first : last + 1] for _, r in region]
        start, end = region[0][0], region[-1][0]
        # Title lines directly above a table: a single filled cell in a wider region.
        while width > 1 and len(rows) > 1 and sum(1 for t in rows[0] if t) == 1:
            builder.add(
                ElementType.PARAGRAPH,
                next(t for t in rows[0] if t),
                SourceLocation(sheet=sheet, row_start=start, row_end=start),
            )
            rows, start = rows[1:], start + 1
        location = SourceLocation(sheet=sheet, row_start=start, row_end=end)
        if width == 1 and len(rows) == 1:
            builder.add(ElementType.PARAGRAPH, rows[0][0], location)
            return
        has_header = looks_like_header(rows[0], rows[1:])
        columns = rows[0] if has_header else []
        data = rows[1:] if has_header else rows
        builder.add(
            ElementType.TABLE,
            table_text(columns, data),
            location,
            table=TableData(
                columns=columns, rows=data, first_data_row=start + (1 if has_header else 0)
            ),
        )

    def _unsupported(self, source: ExtractionSource, warnings: list[ExtractionWarning]) -> None:
        with zipfile.ZipFile(source.path) as zf:
            names = zf.namelist()
        for prefix, code, what in (
            ("xl/charts/chart", "CHARTS_SKIPPED", "charts"),
            ("xl/media/", "IMAGES_SKIPPED", "images"),
        ):
            count = sum(1 for n in names if n.startswith(prefix))
            if count:
                warnings.append(
                    ExtractionWarning(code=code, message=f"{count} {what} were not indexed.")
                )
