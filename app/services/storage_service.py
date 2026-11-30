from pathlib import Path
import os
from uuid import UUID

import boto3
from fastapi import HTTPException, status

from app.config.settings import Settings


class LocalStorageService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = settings.storage_root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(
        self,
        organization_id: str,
        image_id: UUID,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ) -> str:
        if os.getenv("VERCEL") == "1":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Persistent image storage is not configured. Configure Cloudflare R2 before accepting uploads.",
            )
        directory = self.root / organization_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{image_id}{Path(filename).suffix.lower()}"
        target.write_bytes(content)
        return str(target.relative_to(self.root))

    def delete(self, relative_path: str) -> None:
        target = self.root / relative_path
        if target.exists():
            target.unlink()

    def delivery_url(self, relative_path: str, image_id: UUID) -> str:
        base_url = self.settings.denivapx_base_url.rstrip("/") if self.settings.denivapx_base_url else ""
        return f"{base_url}/v1/images/{image_id}/file"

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
        image_id: UUID,
        filename: str,
        content: bytes,
        content_type: str | None = None,
    ) -> str:
        key = f"{organization_id}/{image_id}{Path(filename).suffix.lower()}"
        self.client.put_object(
            Bucket=self.bucket_name,
            Key=key,
            Body=content,
            **({"ContentType": content_type} if content_type else {}),
        )
        return key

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
