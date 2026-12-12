"""Plain text, Markdown and CSV extractors (standard library only)."""

import csv
import re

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

_ENCODINGS = {"utf-8": "utf-8-sig", "utf-16": "utf-16", "cp1252": "cp1252"}


def _encoding(source: ExtractionSource) -> str:
    return _ENCODINGS.get(str(source.details.get("encoding", "utf-8")), "utf-8-sig")


def _encoding_error() -> PermanentError:
    # Detection only samples the start of the file. Replacing bad bytes would silently
    # corrupt text, so the file is rejected instead.
    return PermanentError(
        "TEXT_ENCODING_UNSUPPORTED",
        "The file mixes text encodings. Save it as UTF-8 and upload it again.",
    )


def _read(source: ExtractionSource) -> str:
    try:
        return source.path.read_text(encoding=_encoding(source)).replace("\x00", "")
    except UnicodeError as exc:
        raise _encoding_error() from exc


class PlainTextExtractor:
    name = "plain-text"
    version = "1"

    def extract(self, source: ExtractionSource) -> NormalizedDocument:
        builder = ElementBuilder()
        block: list[str] = []
        start = 1
        lines = _read(source).splitlines()
        for number, line in enumerate([*lines, ""], start=1):
            if line.strip():
                if not block:
                    start = number
                block.append(line.rstrip())
            elif block:
                builder.add(
                    ElementType.PARAGRAPH,
                    "\n".join(block),
                    SourceLocation(row_start=start, row_end=start + len(block) - 1),
                )
                block = []
        return NormalizedDocument(
            format=DocumentFormat.TXT,
            extractor_name=self.name,
            extractor_version=self.version,
            extractor_reason="This is plain text without any layout. A simple reader is "
            "enough: it keeps paragraphs and line numbers and needs no model.",
            elements=builder.elements,
        )


_ATX = re.compile(r"^ {0,3}(#{1,6})(?:\s+(.*?))?(?:\s+#+)?\s*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)\s*$")
_BREAK = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LIST = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])\s+(.*)$")
# Longer lines are never markup. Skipping them keeps hostile input away from the regexes.
_MAX_MARKUP_LINE = 2_000
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def _split_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))
    return [c.strip().replace("\\|", "|") for c in cells]


class MarkdownExtractor:
    """Headings, fenced code, pipe tables, lists and paragraphs. HTML stays plain text."""

    name = "markdown"
    version = "1"

    def extract(self, source: ExtractionSource) -> NormalizedDocument:
        builder = ElementBuilder()
        lines = _read(source).splitlines()
        paragraph: list[str] = []
        para_start = 0

        def loc(first: int, last: int) -> SourceLocation:
            return SourceLocation(row_start=first + 1, row_end=last + 1)

        def flush() -> None:
            if paragraph:
                builder.add(
                    ElementType.PARAGRAPH,
                    "\n".join(paragraph),
                    loc(para_start, para_start + len(paragraph) - 1),
                )
                paragraph.clear()

        i = 0
        while i < len(lines):
            line = lines[i]
            if len(line) > _MAX_MARKUP_LINE:
                flush()
                builder.add(ElementType.PARAGRAPH, line, loc(i, i))
                i += 1
                continue
            following = lines[i + 1] if i + 1 < len(lines) else ""
            if fence := _FENCE.match(line):
                flush()
                end = i + 1
                while end < len(lines) and not lines[end].strip().startswith(fence[1]):
                    end += 1
                last = min(end, len(lines) - 1)
                builder.add(ElementType.CODE, "\n".join(lines[i + 1 : end]), loc(i, last))
                i = end + 1
                continue
            if atx := _ATX.match(line):
                flush()
                builder.heading(atx[2] or "", len(atx[1]), loc(i, i))
            elif paragraph and (setext := _SETEXT.match(line)):
                text = " ".join(paragraph)
                paragraph.clear()
                builder.heading(text, 1 if setext[1][0] == "=" else 2, loc(para_start, i))
            elif _BREAK.match(line):  # a horizontal rule has no content
                flush()
            elif (
                "|" in line
                and "-" in following
                and len(following) <= _MAX_MARKUP_LINE
                and _TABLE_RULE.match(following)
            ):
                flush()
                end = i + 2
                while end < len(lines) and "|" in lines[end] and lines[end].strip():
                    end += 1
                columns = _split_row(line)
                width = len(columns)
                rows = [(_split_row(row) + [""] * width)[:width] for row in lines[i + 2 : end]]
                builder.add(
                    ElementType.TABLE,
                    table_text(columns, rows) or " | ".join(columns),
                    loc(i, end - 1),
                    table=TableData(columns=columns, rows=rows, first_data_row=i + 3),
                )
                i = end
                continue
            elif item := _LIST.match(line):
                flush()
                end = i + 1
                parts = [item[1]]
                # Indented continuation lines belong to the item.
                while (
                    end < len(lines)
                    and lines[end].startswith("  ")
                    and lines[end].strip()
                    and not _LIST.match(lines[end])
                ):
                    parts.append(lines[end].strip())
                    end += 1
                builder.add(ElementType.LIST_ITEM, " ".join(parts), loc(i, end - 1))
                i = end
                continue
            elif line.strip():
                if not paragraph:
                    para_start = i
                paragraph.append(line.strip())
            else:
                flush()
            i += 1
        flush()
        return NormalizedDocument(
            format=DocumentFormat.MARKDOWN,
            extractor_name=self.name,
            extractor_version=self.version,
            extractor_reason="Markdown marks its own headings, lists, tables and code. A "
            "dedicated reader uses these marks directly instead of guessing the structure.",
            elements=builder.elements,
        )


class CsvExtractor:
    name = "csv"
    version = "1"

    def __init__(self, max_cells: int) -> None:
        self.max_cells = max_cells

    def extract(self, source: ExtractionSource) -> NormalizedDocument:
        rows: list[list[str]] = []
        numbers: list[int] = []
        cells = 0
        try:
            with source.path.open(encoding=_encoding(source), newline="") as fh:
                reader = csv.reader(fh, delimiter=str(source.details.get("csv_delimiter", ",")))
                for number, raw in enumerate(reader, start=1):
                    row = [cell_text(c.replace("\x00", "")) for c in raw]
                    if not any(row):
                        continue
                    cells += len(row)
                    if cells > self.max_cells:
                        raise limit_error("or more cells", cells, self.max_cells)
                    rows.append(row)
                    numbers.append(number)
        except UnicodeError as exc:
            raise _encoding_error() from exc
        except csv.Error as exc:
            raise PermanentError("CORRUPT_FILE") from exc

        warnings: list[ExtractionWarning] = []
        builder = ElementBuilder()
        if rows:
            width = max(len(r) for r in rows)
            uneven = sum(1 for r in rows if len(r) != width)
            if uneven:
                warnings.append(
                    ExtractionWarning(
                        code="UNEVEN_ROWS",
                        message=f"{uneven} rows have fewer columns than the widest row. "
                        "Missing values were left empty.",
                    )
                )
            rows = [r + [""] * (width - len(r)) for r in rows]
            has_header = looks_like_header(rows[0], rows[1:])
            columns = rows[0] if has_header else []
            data = rows[1:] if has_header else rows
            if not has_header:
                warnings.append(
                    ExtractionWarning(code="NO_HEADER_ROW", message="No header row was recognised.")
                )
            builder.add(
                ElementType.TABLE,
                table_text(columns, data),
                SourceLocation(row_start=numbers[0], row_end=numbers[-1]),
                table=TableData(
                    columns=columns, rows=data, first_data_row=numbers[1 if has_header else 0]
                ),
            )
        return NormalizedDocument(
            format=DocumentFormat.CSV,
            extractor_name=self.name,
            extractor_version=self.version,
            extractor_reason="This is a CSV file. The CSV reader keeps every row whole and "
            "pairs each value with its column name.",
            elements=builder.elements,
            warnings=warnings,
            stats=DocumentStats(),
        )
