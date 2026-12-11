"""S3 adapter against a real MinIO (docker compose up -d minio)."""

import os
import uuid
from pathlib import Path

import pytest
from app.services.storage import ObjectNotFoundError, S3Storage, document_key


@pytest.fixture
def s3() -> S3Storage:
    endpoint = os.environ.get("TEST_S3_ENDPOINT_URL")
    if not endpoint:
        pytest.skip("TEST_S3_ENDPOINT_URL not set (start `docker compose up -d minio`)")
    storage = S3Storage(
        f"test-{uuid.uuid4().hex[:12]}",
        endpoint_url=endpoint,
        region="us-east-1",
        access_key_id=os.environ["TEST_S3_ACCESS_KEY_ID"],
        secret_access_key=os.environ["TEST_S3_SECRET_ACCESS_KEY"],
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
