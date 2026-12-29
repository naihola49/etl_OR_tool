"""Object storage for stage results shared across processes.

MinIO is the local stand-in for an S3 bucket. Callers pass keys such as
`extracted/2009-10.json`. Extract and transform stay unaware of storage.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

DEFAULT_ENDPOINT = "http://127.0.0.1:9000"
DEFAULT_ACCESS_KEY = "minioadmin"
DEFAULT_SECRET_KEY = "minioadmin"
DEFAULT_BUCKET = "etl-staging"
DEFAULT_REGION = "us-east-1"


class ObjectStoreError(ValueError):
    """Raised when an object cannot be stored or read."""


class ObjectStore(Protocol):
    def put_bytes(self, key: str, data: bytes) -> None: ...

    def get_bytes(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def list_keys(self, prefix: str) -> list[str]: ...


@dataclass(frozen=True)
class MinioSettings:
    endpoint_url: str
    access_key: str
    secret_key: str
    bucket: str
    region: str = DEFAULT_REGION

    @classmethod
    def from_env(cls) -> MinioSettings:
        return cls(
            endpoint_url=os.environ.get("MINIO_ENDPOINT", DEFAULT_ENDPOINT),
            access_key=os.environ.get("MINIO_ACCESS_KEY", DEFAULT_ACCESS_KEY),
            secret_key=os.environ.get("MINIO_SECRET_KEY", DEFAULT_SECRET_KEY),
            bucket=os.environ.get("MINIO_BUCKET", DEFAULT_BUCKET),
            region=os.environ.get("MINIO_REGION", DEFAULT_REGION),
        )


class MemoryObjectStore:
    """In-memory object store for tests."""

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}

    def put_bytes(self, key: str, data: bytes) -> None:
        self._objects[_safe_key(key)] = data

    def get_bytes(self, key: str) -> bytes:
        cleaned = _safe_key(key)
        try:
            return self._objects[cleaned]
        except KeyError as exc:
            raise ObjectStoreError(f"Stage result not found: {cleaned}") from exc

    def exists(self, key: str) -> bool:
        return _safe_key(key) in self._objects

    def list_keys(self, prefix: str) -> list[str]:
        cleaned = prefix.lstrip("/")
        return sorted(key for key in self._objects if key.startswith(cleaned))


class MinioObjectStore:
    """S3-compatible MinIO store used as the pipeline hot bucket."""

    def __init__(self, settings: MinioSettings | None = None) -> None:
        self.settings = settings or MinioSettings.from_env()
        self._client: BaseClient = boto3.client(
            "s3",
            endpoint_url=self.settings.endpoint_url,
            aws_access_key_id=self.settings.access_key,
            aws_secret_access_key=self.settings.secret_key,
            region_name=self.settings.region,
            config=Config(s3={"addressing_style": "path"}),
        )
        self.ensure_bucket()

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.settings.bucket)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code not in {"404", "NoSuchBucket", "NotFound"}:
                raise ObjectStoreError(
                    f"MinIO bucket {self.settings.bucket} is unavailable"
                ) from exc
            self._client.create_bucket(Bucket=self.settings.bucket)
        except BotoCoreError as exc:
            raise ObjectStoreError(
                f"MinIO is unavailable at {self.settings.endpoint_url}"
            ) from exc

    def put_bytes(self, key: str, data: bytes) -> None:
        cleaned = _safe_key(key)
        try:
            self._client.put_object(
                Bucket=self.settings.bucket,
                Key=cleaned,
                Body=data,
                ContentType="application/json",
            )
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreError(f"Could not write {cleaned}") from exc

    def get_bytes(self, key: str) -> bytes:
        cleaned = _safe_key(key)
        try:
            response = self._client.get_object(
                Bucket=self.settings.bucket,
                Key=cleaned,
            )
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectStoreError(f"Stage result not found: {cleaned}") from exc
            raise ObjectStoreError(f"Could not read {cleaned}") from exc
        except BotoCoreError as exc:
            raise ObjectStoreError(f"Could not read {cleaned}") from exc
        body = response["Body"].read()
        if not isinstance(body, bytes):
            raise ObjectStoreError(f"{cleaned} did not return bytes")
        return body

    def exists(self, key: str) -> bool:
        cleaned = _safe_key(key)
        try:
            self._client.head_object(Bucket=self.settings.bucket, Key=cleaned)
        except ClientError as exc:
            error_code = str(exc.response.get("Error", {}).get("Code", ""))
            if error_code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise ObjectStoreError(f"Could not read {cleaned}") from exc
        except BotoCoreError as exc:
            raise ObjectStoreError(f"Could not read {cleaned}") from exc
        return True

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        continuation: str | None = None
        try:
            while True:
                kwargs: dict[str, str] = {
                    "Bucket": self.settings.bucket,
                    "Prefix": prefix,
                }
                if continuation is not None:
                    kwargs["ContinuationToken"] = continuation
                response = self._client.list_objects_v2(**kwargs)
                for item in response.get("Contents", []):
                    key = item.get("Key")
                    if isinstance(key, str):
                        keys.append(key)
                if not response.get("IsTruncated"):
                    break
                continuation = response.get("NextContinuationToken")
                if not isinstance(continuation, str):
                    break
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreError(f"Could not list objects under {prefix}") from exc
        return keys


def minio_available(settings: MinioSettings | None = None) -> bool:
    resolved = settings or MinioSettings.from_env()
    client = boto3.client(
        "s3",
        endpoint_url=resolved.endpoint_url,
        aws_access_key_id=resolved.access_key,
        aws_secret_access_key=resolved.secret_key,
        region_name=resolved.region,
        config=Config(
            s3={"addressing_style": "path"},
            connect_timeout=1,
            read_timeout=1,
            retries={"max_attempts": 1},
        ),
    )
    try:
        client.list_buckets()
    except (BotoCoreError, ClientError):
        return False
    return True


def _safe_key(key: str) -> str:
    cleaned = key.strip().lstrip("/")
    if not cleaned or cleaned.endswith("/") or ".." in cleaned.split("/"):
        raise ObjectStoreError(f"invalid object key: {key}")
    return cleaned
