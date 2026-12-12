"""S3 adapter over HTTP: against moto's S3 server by default, or a real service when
TEST_S3_ENDPOINT_URL is set (`docker compose up -d object-storage`)."""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from moto.server import ThreadedMotoServer

from app.services.storage import ObjectNotFoundError, S3Storage, StorageError, document_key


@pytest.fixture
def endpoint() -> Iterator[str]:
    real = os.environ.get("TEST_S3_ENDPOINT_URL")
    if real:
        yield real
        return
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


@pytest.fixture
def s3(endpoint: str) -> S3Storage:
    storage = S3Storage(
        f"test-{uuid.uuid4().hex[:12]}",
        endpoint_url=endpoint,
        region="us-east-1",
        access_key_id=os.environ.get("TEST_S3_ACCESS_KEY_ID", "test"),
        secret_access_key=os.environ.get("TEST_S3_SECRET_ACCESS_KEY", "test"),
    )
    assert storage.ensure_bucket() is True
    assert storage.ensure_bucket() is False
    return storage


def test_s3_roundtrip(s3: S3Storage, tmp_path: Path) -> None:
    src = tmp_path / "f"
    src.write_bytes(b"payload")
    key = document_key(uuid.uuid4(), uuid.uuid4())
    s3.put_file(key, src, "text/plain")
    assert s3.exists(key)
    assert s3.open(key).read() == b"payload"
    s3.delete(key)
    assert not s3.exists(key)
    with pytest.raises(ObjectNotFoundError):
        s3.open(key)
    s3.check()


def test_s3_unreachable_is_a_storage_error(tmp_path: Path) -> None:
    storage = S3Storage(
        "b",
        endpoint_url="http://127.0.0.1:9",
        region="us-east-1",
        access_key_id="x",
        secret_access_key="x",
    )
    src = tmp_path / "f"
    src.write_bytes(b"x")
    key = document_key(uuid.uuid4(), uuid.uuid4())
    for call in (
        lambda: storage.put_file(key, src, "text/plain"),
        lambda: storage.open(key),
        lambda: storage.exists(key),
        lambda: storage.delete(key),
        storage.check,
    ):
        with pytest.raises(StorageError):
            call()
