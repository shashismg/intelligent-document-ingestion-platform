import uuid
from pathlib import Path

import pytest

from app.services.ingestion.filenames import sanitize_display_name
from app.services.storage import LocalFileStorage, ObjectNotFoundError, document_key


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\windows\\system32\\evil.docx", "evil.docx"),
        ("/abs/path/file.txt", "file.txt"),
        ("bad\x00name\x07.txt", "badname.txt"),
        ("invoice‮gpj.exe.pdf", "invoicegpj.exe.pdf"),  # bidi override removed
        ("  spaced  .md ", "spaced  .md"),
        ("..", "unnamed"),
        ("", "unnamed"),
        (None, "unnamed"),
    ],
)
def test_sanitize_display_name(raw: str | None, expected: str) -> None:
    assert sanitize_display_name(raw) == expected


def test_long_name_truncated_keeping_extension() -> None:
    name = sanitize_display_name("a" * 500 + ".xlsx")
    assert len(name) == 200 and name.endswith(".xlsx")


def test_document_key_has_no_filename() -> None:
    t, d = uuid.uuid4(), uuid.uuid4()
    assert document_key(t, d) == f"tenants/{t}/documents/{d}/original"


def test_local_storage_roundtrip(tmp_path: Path) -> None:
    storage = LocalFileStorage(tmp_path / "root")
    src = tmp_path / "src"
    src.write_bytes(b"payload")
    key = document_key(uuid.uuid4(), uuid.uuid4())
    storage.put_file(key, src, "text/plain")
    assert storage.exists(key)
    with storage.open(key) as fh:
        assert fh.read() == b"payload"
    assert (tmp_path / "root" / key).stat().st_mode & 0o777 == 0o600
    storage.delete(key)
    storage.delete(key)  # idempotent
    assert not storage.exists(key)
    with pytest.raises(ObjectNotFoundError):
        storage.open(key)
    storage.check()


@pytest.mark.parametrize(
    "key",
    [
        "../escape",
        "/abs/key",
        "a/../../b",
        "UPPER/case",
        "a//b",
        "trailing/",
        "",
        "spaces in key",
        "tenants/x/../../etc",
    ],
)
def test_local_storage_rejects_unsafe_keys(tmp_path: Path, key: str) -> None:
    storage = LocalFileStorage(tmp_path / "root")
    with pytest.raises(ValueError, match="invalid storage key"):
        storage.exists(key)
