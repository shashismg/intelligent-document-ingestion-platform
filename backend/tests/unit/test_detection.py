from pathlib import Path

import pytest
from app.services.detection.detector import ZipLimits, detect
from app.services.detection.errors import FileRejectedError
from app.services.detection.formats import DocumentFormat

from tests.fixtures import files

LIMITS = ZipLimits(
    max_entries=1000, max_uncompressed_bytes=50 * 1024 * 1024, max_compression_ratio=100
)


def _detect(tmp_path: Path, name: str, data: bytes) -> DocumentFormat:
    path = tmp_path / "upload.bin"  # stored name is irrelevant: only `name` is "declared"
    path.write_bytes(data)
    return detect(path, name, LIMITS).format


def _rejected(tmp_path: Path, name: str, data: bytes) -> str:
    with pytest.raises(FileRejectedError) as exc:
        _detect(tmp_path, name, data)
    return exc.value.code


@pytest.mark.parametrize(
    "name,data,expected",
    [
        ("a.pdf", files.pdf_bytes(), DocumentFormat.PDF),
        ("a.PDF", files.pdf_bytes(), DocumentFormat.PDF),
        ("a.docx", files.ooxml_bytes("docx"), DocumentFormat.DOCX),
        ("a.pptx", files.ooxml_bytes("pptx"), DocumentFormat.PPTX),
        ("a.xlsx", files.ooxml_bytes("xlsx"), DocumentFormat.XLSX),
        ("a.csv", b"name,qty\nwidget,3\ngadget,5\n", DocumentFormat.CSV),
        ("a.csv", b"name;qty\nwidget;3\n", DocumentFormat.CSV),
        ("a.txt", "Plain text with ünïcode.\n".encode(), DocumentFormat.TXT),
        ("a.md", b"# Title\n\nBody\n", DocumentFormat.MARKDOWN),
        ("a.markdown", b"# Title\n", DocumentFormat.MARKDOWN),
        ("a.txt", "caf\xe9 cr\xe8me".encode("cp1252"), DocumentFormat.TXT),
        ("a.txt", "UTF-16 text".encode("utf-16"), DocumentFormat.TXT),
        ("a.txt", b"\xef\xbb\xbfBOM text", DocumentFormat.TXT),
    ],
)
def test_supported_formats_detected(
    tmp_path: Path, name: str, data: bytes, expected: DocumentFormat
) -> None:
    assert _detect(tmp_path, name, data) == expected


@pytest.mark.parametrize(
    "name,data,code",
    [
        # extension / content disagreement (spoofing)
        ("report.docx", files.pdf_bytes(), "FORMAT_MISMATCH"),
        ("report.pdf", b"just some text", "FORMAT_MISMATCH"),
        ("sheet.xlsx", files.ooxml_bytes("docx"), "FORMAT_MISMATCH"),
        ("notes.txt", files.pdf_bytes(), "FORMAT_MISMATCH"),
        ("data.csv", files.ooxml_bytes("xlsx"), "FORMAT_MISMATCH"),
        # disallowed or unknown types
        ("photo.png", files.PNG, "UNSUPPORTED_EXTENSION"),
        ("setup.exe", files.EXE, "UNSUPPORTED_EXTENSION"),
        ("noextension", b"text", "UNSUPPORTED_EXTENSION"),
        ("archive.zip", b"PK\x03\x04", "UNSUPPORTED_EXTENSION"),
        ("macro.docm", files.ooxml_bytes("docm"), "UNSUPPORTED_EXTENSION"),
        ("image.pdf", files.PNG, "UNSUPPORTED_FORMAT"),
        ("program.pdf", files.EXE, "UNSUPPORTED_FORMAT"),
        ("binary.txt", b"abc\x00\x01\x02def", "UNSUPPORTED_FORMAT"),
        ("binary.txt", bytes(range(1, 32)) * 50, "UNSUPPORTED_FORMAT"),
        ("archive.docx", files.ooxml_bytes("docx", content_types=False), "UNSUPPORTED_FORMAT"),
        ("template.docx", files.ooxml_bytes("dotx"), "UNSUPPORTED_FORMAT"),
        # dangerous or unreadable content
        ("macro.docx", files.ooxml_bytes("docm"), "MACRO_ENABLED"),
        (
            "macro.xlsx",
            files.ooxml_bytes("xlsx", extra={"xl/vbaProject.bin": b"x"}),
            "MACRO_ENABLED",
        ),
        ("secret.pdf", files.pdf_bytes(encrypted=True), "ENCRYPTED_DOCUMENT"),
        ("secret.docx", files.ole2_bytes(encrypted=True), "ENCRYPTED_DOCUMENT"),
        ("old.docx", files.ole2_bytes(), "LEGACY_OFFICE_FORMAT"),
        ("bomb.docx", files.zip_bomb_bytes(), "ARCHIVE_LIMIT_EXCEEDED"),
        ("broken.docx", b"PK\x03\x04" + b"garbage" * 20, "CORRUPT_FILE"),
        ("ragged.csv", b"a,b,c\n1,2\n3,4,5,6\n", "CORRUPT_FILE"),
        ("empty.txt", b"", "EMPTY_FILE"),
        ("blank.txt", b"   \n\n\t ", "EMPTY_FILE"),
    ],
)
def test_rejections(tmp_path: Path, name: str, data: bytes, code: str) -> None:
    assert _rejected(tmp_path, name, data) == code


def test_too_many_zip_entries(tmp_path: Path) -> None:
    data = files.ooxml_bytes("docx", extra={f"word/p{i}.xml": b"x" for i in range(20)})
    path = tmp_path / "f"
    path.write_bytes(data)
    with pytest.raises(FileRejectedError) as exc:
        detect(path, "a.docx", ZipLimits(10, 10**9, 100))
    assert exc.value.code == "ARCHIVE_LIMIT_EXCEEDED"


def test_total_uncompressed_limit(tmp_path: Path) -> None:
    data = files.ooxml_bytes("docx", extra={"word/big.xml": b"x" * 5000})
    path = tmp_path / "f"
    path.write_bytes(data)
    with pytest.raises(FileRejectedError) as exc:
        detect(path, "a.docx", ZipLimits(1000, 1000, 10**6))
    assert exc.value.code == "ARCHIVE_LIMIT_EXCEEDED"


def test_csv_details_recorded(tmp_path: Path) -> None:
    path = tmp_path / "f"
    path.write_bytes(b"a\tb\tc\n1\t2\t3\n")
    result = detect(path, "x.csv", LIMITS)
    assert result.details["csv_delimiter"] == "\t"
    assert result.details["csv_columns"] == 3
    assert result.mime_type == "text/csv"


def test_rejection_messages_are_user_safe(tmp_path: Path) -> None:
    with pytest.raises(FileRejectedError) as exc:
        _detect(tmp_path, "x.docx", files.pdf_bytes())
    assert str(tmp_path) not in exc.value.message
    assert "Traceback" not in exc.value.message
