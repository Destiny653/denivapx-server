"""Cloudflare R2 storage provider boundary for the Django service.

R2 is S3-compatible. Credentials are loaded from environment variables and
never returned to clients. The provider is intentionally isolated from Django
models so school, inventory, and other applications use the same service.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO, Protocol


@dataclass(frozen=True)
class R2Config:
    account_id: str
    access_key_id: str
    secret_access_key: str
    bucket_name: str
    endpoint_url: str
    public_base_url: str | None = None

    @classmethod
    def from_env(cls, environ: dict[str, str]) -> "R2Config":
        required = {
            "account_id": "R2_ACCOUNT_ID",
            "access_key_id": "R2_ACCESS_KEY_ID",
            "secret_access_key": "R2_SECRET_ACCESS_KEY",
            "bucket_name": "R2_BUCKET_NAME",
            "endpoint_url": "R2_ENDPOINT_URL",
        }
        missing = [key for field, key in required.items() if not (environ.get(key) or "").strip()]
        if missing:
            raise RuntimeError(f"Missing R2 configuration: {', '.join(missing)}")
        return cls(
            account_id=environ["R2_ACCOUNT_ID"],
            access_key_id=environ["R2_ACCESS_KEY_ID"],
            secret_access_key=environ["R2_SECRET_ACCESS_KEY"],
            bucket_name=environ["R2_BUCKET_NAME"],
            endpoint_url=environ["R2_ENDPOINT_URL"].rstrip("/"),
            public_base_url=(environ.get("R2_PUBLIC_BASE_URL") or "").rstrip("/") or None,
        )


class ObjectStorageProvider(Protocol):
    def upload(self, key: str, stream: BinaryIO, *, content_type: str, size: int) -> None: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def presigned_upload_url(self, key: str, *, expires_seconds: int = 900) -> str: ...
    def presigned_download_url(self, key: str, *, expires_seconds: int = 300) -> str: ...


class CloudflareR2Provider:
    """S3-compatible R2 adapter.

    boto3 is imported only when the adapter is constructed, keeping the
    repository importable in environments that have not installed runtime
    storage dependencies yet.
    """

    def __init__(self, config: R2Config):
        import boto3

        self.config = config
        self.client = boto3.client(
            "s3",
            endpoint_url=config.endpoint_url,
            aws_access_key_id=config.access_key_id,
            aws_secret_access_key=config.secret_access_key,
            region_name="auto",
        )

    def upload(self, key: str, stream: BinaryIO, *, content_type: str, size: int) -> None:
        self.client.upload_fileobj(
            stream,
            self.config.bucket_name,
            key,
            ExtraArgs={"ContentType": content_type, "ContentLength": size},
        )

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.config.bucket_name, Key=key)
            return True
        except self.client.exceptions.ClientError as error:
            if error.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.config.bucket_name, Key=key)

    def presigned_upload_url(self, key: str, *, expires_seconds: int = 900) -> str:
        return self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.config.bucket_name, "Key": key},
            ExpiresIn=expires_seconds,
        )

    def presigned_download_url(self, key: str, *, expires_seconds: int = 300) -> str:
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.config.bucket_name, "Key": key},
            ExpiresIn=expires_seconds,
        )

    def public_url(self, key: str) -> str | None:
        return f"{self.config.public_base_url}/{key}" if self.config.public_base_url else None
