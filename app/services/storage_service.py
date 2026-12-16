from hashlib import sha256
from pathlib import Path
import os
from urllib.parse import urlparse
from uuid import UUID

import boto3
from fastapi import HTTPException, status

from app.config.settings import Settings

IMMUTABLE_PUBLIC_CACHE_CONTROL = "public, max-age=31536000, immutable"
PRIVATE_NO_STORE_CACHE_CONTROL = "private, no-store"


def detect_cdn_cache_mode(public_base_url: str | None) -> str:
    if not public_base_url or not public_base_url.strip():
        return "origin_direct"
    host = (urlparse(public_base_url.strip()).hostname or "").lower()
    if host == "r2.dev" or host.endswith(".r2.dev"):
        return "r2_dev_unoptimized"
    return "cloudflare_custom_domain" if host else "origin_direct"


def content_version_hash(content: bytes) -> str:
    return sha256(content).hexdigest()[:12]


class LocalStorageService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.storage_root
        self.root.mkdir(parents=True, exist_ok=True)
        self.cdn_cache_mode = "origin_direct"

    def save(
        self,
        organization_id: str,
        image_id: UUID | str,
        filename: str,
        content: bytes,
        content_type: str | None = None,
        cache_control: str | None = None,
    ) -> str:
        if os.getenv("VERCEL") == "1":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Persistent image storage is not configured. Configure Cloudflare R2 before accepting uploads.",
            )
        directory = self.root / organization_id
        directory.mkdir(parents=True, exist_ok=True)
        version = content_version_hash(content)
        target = directory / f"{image_id}-{version}{Path(filename).suffix.lower()}"
        target.write_bytes(content)
        return str(target.relative_to(self.root))

    def read(self, relative_path: str) -> bytes:
        target = self.file_path(relative_path)
        return target.read_bytes()

    def delete(self, relative_path: str) -> None:
        target = self.root / relative_path
        if target.exists():
            target.unlink()

    def delivery_url(self, relative_path: str, image_id: UUID) -> str:
        base_url = self.settings.denivapx_base_url.rstrip("/") if self.settings.denivapx_base_url else ""
        stem = Path(relative_path).stem
        version = stem.rsplit("-", 1)[-1] if "-" in stem else ""
        suffix = f"?v={version}" if version and len(version) <= 16 else ""
        return f"{base_url}/v1/images/{image_id}/file{suffix}"

    def file_path(self, relative_path: str) -> Path:
        target = (self.root / relative_path).resolve()
        if self.root.resolve() not in target.parents:
            raise ValueError("Invalid image storage path")
        return target


class CloudflareR2StorageService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.bucket_name = settings.r2_bucket_name
        self.public_base_url = settings.r2_public_base_url.rstrip("/") if settings.r2_public_base_url else None
        self.cdn_cache_mode = detect_cdn_cache_mode(self.public_base_url)
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.r2_endpoint_url,
            aws_access_key_id=settings.r2_access_key_id,
            aws_secret_access_key=settings.r2_secret_access_key,
            region_name="auto",
        )

    def save(
        self,
        organization_id: str,
        image_id: UUID | str,
        filename: str,
        content: bytes,
        content_type: str | None = None,
        cache_control: str | None = None,
    ) -> str:
        version = content_version_hash(content)
        key = f"{organization_id}/{image_id}-{version}{Path(filename).suffix.lower()}"
        effective_cache_control = cache_control or (
            IMMUTABLE_PUBLIC_CACHE_CONTROL if self.public_base_url else PRIVATE_NO_STORE_CACHE_CONTROL
        )
        put_kwargs: dict[str, object] = {
            "Bucket": self.bucket_name,
            "Key": key,
            "Body": content,
            "CacheControl": effective_cache_control,
        }
        if content_type:
            put_kwargs["ContentType"] = content_type
        self.client.put_object(**put_kwargs)
        return key

    def read(self, key: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket_name, Key=key)
        return response["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket_name, Key=key)

    def delivery_url(self, key: str, image_id: UUID) -> str:
        if self.public_base_url:
            return f"{self.public_base_url}/{key}"
        return self.client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket_name, "Key": key},
            ExpiresIn=3600,
        )

    def file_path(self, key: str) -> None:
        raise ValueError("R2 objects are delivered by redirect, not local file paths")


def create_storage_service(settings: Settings) -> LocalStorageService | CloudflareR2StorageService:
    if settings.r2_configured:
        return CloudflareR2StorageService(settings)
    return LocalStorageService(settings)
