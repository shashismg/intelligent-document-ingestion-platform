"""Supported formats, their extensions and canonical MIME types."""

from enum import StrEnum


class DocumentFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    PPTX = "pptx"
    XLSX = "xlsx"
    CSV = "csv"
    TXT = "txt"
    MARKDOWN = "markdown"


_OOXML = "application/vnd.openxmlformats-officedocument"
MIME_TYPES: dict[DocumentFormat, str] = {
    DocumentFormat.PDF: "application/pdf",
    DocumentFormat.DOCX: f"{_OOXML}.wordprocessingml.document",
    DocumentFormat.PPTX: f"{_OOXML}.presentationml.presentation",
    DocumentFormat.XLSX: f"{_OOXML}.spreadsheetml.sheet",
    DocumentFormat.CSV: "text/csv",
    DocumentFormat.TXT: "text/plain",
    DocumentFormat.MARKDOWN: "text/markdown",
}

# Extension -> formats the content is allowed to be. The content decides; the extension
# only has to agree with it.
EXTENSIONS: dict[str, DocumentFormat] = {
    ".pdf": DocumentFormat.PDF,
    ".docx": DocumentFormat.DOCX,
    ".pptx": DocumentFormat.PPTX,
    ".xlsx": DocumentFormat.XLSX,
    ".csv": DocumentFormat.CSV,
    ".txt": DocumentFormat.TXT,
    ".md": DocumentFormat.MARKDOWN,
    ".markdown": DocumentFormat.MARKDOWN,
}

TEXT_FORMATS = frozenset({DocumentFormat.CSV, DocumentFormat.TXT, DocumentFormat.MARKDOWN})


def primary_extension(fmt: DocumentFormat) -> str:
    return next(ext for ext, f in EXTENSIONS.items() if f == fmt)
