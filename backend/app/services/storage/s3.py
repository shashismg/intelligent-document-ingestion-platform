"""S3-compatible storage (SeaweedFS locally, AWS S3 in production). Bucket must be private."""

import tempfile
from pathlib import Path
from typing import Any, BinaryIO, cast

import boto3
from boto3.exceptions import Boto3Error
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.services.storage.base import ObjectNotFoundError, StorageError, validate_key

_SPOOL_BYTES = 8 * 1024 * 1024


class S3Storage:
    name = "s3"

    def __init__(
        self,
        bucket: str,
        *,
        endpoint_url: str | None,
        region: str,
        access_key_id: str | None,
        secret_access_key: str | None,
        server_side_encryption: str | None = None,
    ) -> None:
        self.extra_args = (
            {"ServerSideEncryption": server_side_encryption} if server_side_encryption else {}
        )
        self.bucket = bucket
        self.client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            region_name=region,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=3,
                read_timeout=30,
                s3={"addressing_style": "path"},
            ),
        )

    def put_file(self, key: str, source: Path, content_type: str) -> None:
        try:
            self.client.upload_file(
                str(source),
                self.bucket,
                validate_key(key),
                ExtraArgs={"ContentType": content_type, **self.extra_args},
            )
        except (BotoCoreError, ClientError, Boto3Error) as exc:
            raise StorageError("object storage write failed") from exc

    def open(self, key: str) -> BinaryIO:
        # Download fully before returning, so a dropped connection surfaces here as a
        # StorageError and not in the caller's read loop. Large files spill to disk.
        target = tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES)  # noqa: SIM115
        try:
            self.client.download_fileobj(self.bucket, validate_key(key), target)
        except ClientError as exc:
            target.close()
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise ObjectNotFoundError(key) from exc
            raise StorageError("object storage read failed") from exc
        except (BotoCoreError, Boto3Error) as exc:
            target.close()
            raise StorageError("object storage read failed") from exc
        target.seek(0)
        return cast(BinaryIO, target)

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=validate_key(key))
        except (BotoCoreError, ClientError) as exc:
            raise StorageError("object storage delete failed") from exc

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=validate_key(key))
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise StorageError("object storage head failed") from exc
        except BotoCoreError as exc:
            raise StorageError("object storage head failed") from exc

    def ensure_bucket(self) -> bool:
        """Create the (private) bucket if missing. Returns True if it was created."""
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return False
        except ClientError:
            self.client.create_bucket(Bucket=self.bucket)
            return True

    def check(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except (BotoCoreError, ClientError) as exc:
            raise StorageError("object storage unavailable") from exc
