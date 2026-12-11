"""Content-based file type detection (ADR-0002).

The file content decides the format. The extension must agree with it, and the
client-declared MIME type is only recorded. Nothing here executes or fully parses the
document. It reads signatures, the ZIP directory and a text sample. Deep validation
happens later, in the extraction stage of the worker.
"""

import codecs
import csv
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.services.detection.errors import FileRejectedError
from app.services.detection.formats import (
    EXTENSIONS,
    MIME_TYPES,
    TEXT_FORMATS,
    DocumentFormat,
)

TEXT_SAMPLE_BYTES = 64 * 1024
PDF_TRAILER_SCAN_BYTES = 64 * 1024
MAX_CONTROL_CHAR_RATIO = 0.01

# Signatures of common formats we do not accept, for clearer error messages.
_OTHER_SIGNATURES: list[tuple[bytes, str]] = [
    (b"\x89PNG\r\n\x1a\n", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"GIF8", "image"),
    (b"II*\x00", "image"),
    (b"MM\x00*", "image"),
    (b"\x1f\x8b", "compressed archive"),
    (b"7z\xbc\xaf\x27\x1c", "compressed archive"),
    (b"Rar!", "compressed archive"),
    (b"MZ", "executable"),
    (b"\x7fELF", "executable"),
    (b"{\\rtf", "RTF document"),
]
_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP = b"PK\x03\x04"

_OOXML = "application/vnd.openxmlformats-officedocument"
_OOXML_MAIN_TYPES: dict[str, DocumentFormat] = {
    f"{_OOXML}.wordprocessingml.document.main+xml": DocumentFormat.DOCX,
    f"{_OOXML}.presentationml.presentation.main+xml": DocumentFormat.PPTX,
    f"{_OOXML}.spreadsheetml.sheet.main+xml": DocumentFormat.XLSX,
}
_OOXML_MACRO_MARKERS = ("macroEnabled", "vbaProject")


@dataclass(frozen=True)
class ZipLimits:
    max_entries: int
    max_uncompressed_bytes: int
    max_compression_ratio: int


@dataclass(frozen=True)
class DetectionResult:
    format: DocumentFormat
    mime_type: str
    details: dict[str, str | int] = field(default_factory=dict)


def extension_of(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot > 0 else ""


def detect(path: Path, filename: str, zip_limits: ZipLimits) -> DetectionResult:
    ext = extension_of(filename)
    expected = EXTENSIONS.get(ext)
    if expected is None:
        allowed = ", ".join(sorted(EXTENSIONS))
        raise FileRejectedError(
            "UNSUPPORTED_EXTENSION",
            f"File type '{ext or '(none)'}' is not supported. Allowed: {allowed}.",
        )
    if path.stat().st_size == 0:
        raise FileRejectedError("EMPTY_FILE", "The file is empty.")

    with path.open("rb") as fh:
        head = fh.read(TEXT_SAMPLE_BYTES)

    detected, details = _detect_content(path, head, expected, zip_limits)
    if detected != expected:
        raise FileRejectedError(
            "FORMAT_MISMATCH",
            f"The file extension '{ext}' does not match its content "
            f"(detected {detected.value.upper()}).",
        )
    return DetectionResult(format=detected, mime_type=MIME_TYPES[detected], details=details)


def _detect_content(
    path: Path, head: bytes, expected: DocumentFormat, zip_limits: ZipLimits
) -> tuple[DocumentFormat, dict[str, str | int]]:
    if b"%PDF-" in head[:1024]:
        _check_pdf(path)
        return DocumentFormat.PDF, {}
    if head.startswith(_ZIP):
        return _detect_ooxml(path, zip_limits), {}
    if head.startswith(_OLE2):
        if "EncryptedPackage".encode("utf-16-le") in head:
            raise FileRejectedError(
                "ENCRYPTED_DOCUMENT",
                "The document is password-protected. Remove the password and upload again.",
            )
        raise FileRejectedError(
            "LEGACY_OFFICE_FORMAT",
            "Legacy Office formats (.doc, .xls, .ppt) are not supported. "
            "Save the file as .docx, .xlsx or .pptx and upload again.",
        )
    for signature, kind in _OTHER_SIGNATURES:
        if head.startswith(signature):
            raise FileRejectedError(
                "UNSUPPORTED_FORMAT",
                f"The file content is a {kind}, which is not a supported document type.",
            )
    return _detect_text(head, expected)


def _check_pdf(path: Path) -> None:
    size = path.stat().st_size
    with path.open("rb") as fh:
        fh.seek(max(0, size - PDF_TRAILER_SCAN_BYTES))
        tail = fh.read()
    if b"/Encrypt" in tail:
        raise FileRejectedError(
            "ENCRYPTED_DOCUMENT",
            "The PDF is encrypted or password-protected. Remove the protection and upload again.",
        )


def _detect_ooxml(path: Path, limits: ZipLimits) -> DocumentFormat:
    try:
        with zipfile.ZipFile(path) as zf:
            infos = zf.infolist()
            if len(infos) > limits.max_entries:
                raise _archive_limit()
            total = 0
            for info in infos:
                total += info.file_size
                if total > limits.max_uncompressed_bytes:
                    raise _archive_limit()
                if (
                    info.compress_size > 0
                    and info.file_size > 1024 * 1024
                    and info.file_size / info.compress_size > limits.max_compression_ratio
                ):
                    raise _archive_limit()
                if info.filename.lower().endswith("vbaproject.bin"):
                    raise _macro_enabled()
            try:
                ct_info = zf.getinfo("[Content_Types].xml")
            except KeyError:
                raise FileRejectedError(
                    "UNSUPPORTED_FORMAT",
                    "ZIP archives are not supported. Upload documents individually.",
                ) from None
            if ct_info.file_size > 1024 * 1024:
                raise _archive_limit()
            content_types = zf.read(ct_info).decode("utf-8", errors="replace")
    except zipfile.BadZipFile as exc:
        raise FileRejectedError("CORRUPT_FILE", "The file is damaged or incomplete.") from exc

    if any(marker in content_types for marker in _OOXML_MACRO_MARKERS):
        raise _macro_enabled()
    for main_type, fmt in _OOXML_MAIN_TYPES.items():
        if main_type in content_types:
            return fmt
    raise FileRejectedError(
        "UNSUPPORTED_FORMAT",
        "This Office file type (for example a template) is not supported.",
    )


def _archive_limit() -> FileRejectedError:
    return FileRejectedError(
        "ARCHIVE_LIMIT_EXCEEDED",
        "The document expands beyond the allowed size and cannot be processed.",
    )


def _macro_enabled() -> FileRejectedError:
    return FileRejectedError(
        "MACRO_ENABLED",
        "Macro-enabled documents are not accepted. Save the file without macros and upload again.",
    )


def _decode_sample(head: bytes) -> tuple[str, str]:
    """Decode a (possibly truncated) sample. Returns (text, encoding)."""
    if head.startswith(codecs.BOM_UTF16_LE) or head.startswith(codecs.BOM_UTF16_BE):
        decoder = codecs.getincrementaldecoder("utf-16")()
        return decoder.decode(head, final=False), "utf-16"
    if b"\x00" in head:
        raise FileRejectedError(
            "UNSUPPORTED_FORMAT", "The file appears to be binary, not a text document."
        )
    try:
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        return decoder.decode(head, final=False), "utf-8"
    except UnicodeDecodeError:
        # cp1252 decodes almost any byte sequence; the control-character check below
        # filters out binary content that slips through.
        try:
            return head.decode("cp1252"), "cp1252"
        except UnicodeDecodeError as exc:
            raise FileRejectedError(
                "TEXT_ENCODING_UNSUPPORTED",
                "The text encoding is not supported. Save the file as UTF-8 and upload again.",
            ) from exc


def _detect_text(
    head: bytes, expected: DocumentFormat
) -> tuple[DocumentFormat, dict[str, str | int]]:
    text, encoding = _decode_sample(head)
    if not text.strip():
        raise FileRejectedError("EMPTY_FILE", "The file contains no text.")
    controls = sum(1 for ch in text if unicodedata.category(ch) == "Cc" and ch not in "\t\n\r\f")
    if controls / len(text) > MAX_CONTROL_CHAR_RATIO:
        raise FileRejectedError(
            "UNSUPPORTED_FORMAT", "The file appears to be binary, not a text document."
        )
    if expected not in TEXT_FORMATS:
        # e.g. "report.pdf" that is really plain text: reported as a mismatch by the caller.
        return DocumentFormat.TXT, {}
    details: dict[str, str | int] = {"encoding": encoding}
    if expected == DocumentFormat.CSV:
        details.update(_check_csv(text))
    return expected, details


def _check_csv(text: str) -> dict[str, str | int]:
    """Require a consistent column count across the sampled rows."""
    lines = text.splitlines()
    if len(text) >= TEXT_SAMPLE_BYTES - 4 and len(lines) > 1:
        lines = lines[:-1]  # last line of a truncated sample may be partial
    sample = "\n".join(lines[:200])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
    rows = [r for r in csv.reader(sample.splitlines(), delimiter=delimiter) if r]
    if not rows:
        raise FileRejectedError("EMPTY_FILE", "The CSV file contains no rows.")
    widths = {len(r) for r in rows}
    if len(widths) > 1:
        raise FileRejectedError(
            "CORRUPT_FILE",
            "The CSV rows have inconsistent column counts. Check the delimiter and quoting.",
        )
    return {"csv_delimiter": delimiter, "csv_columns": widths.pop()}
