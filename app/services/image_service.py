from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.config.settings import Settings
from app.schemas.image import ImageResponse
from app.services.storage_service import LocalStorageService


class ImageService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.storage = LocalStorageService(settings)
        self.records: dict[UUID, ImageResponse] = {}
        self.paths: dict[UUID, str] = {}

    def upload(self, organization_id: str, filename: str, content_type: str, content: bytes, title: str | None, description: str | None) -> ImageResponse:
        image_id = uuid4()
        relative_path = self.storage.save(organization_id, image_id, filename, content)
        base_url = self.settings.denivapx_base_url.rstrip("/") if self.settings.denivapx_base_url else ""
        item = ImageResponse(id=image_id, filename=filename, title=title, description=description, content_type=content_type or "application/octet-stream", size_bytes=len(content), url=f"{base_url}/v1/images/{image_id}", created_at=datetime.now(timezone.utc))
        self.records[image_id] = item
        self.paths[image_id] = relative_path
        return item

    def list(self, limit: int = 50, offset: int = 0) -> list[ImageResponse]:
        records = sorted(self.records.values(), key=lambda item: item.created_at, reverse=True)
        return records[offset:offset + limit]

    def delete(self, image_id: UUID) -> bool:
        if image_id not in self.records:
            return False
        self.storage.delete(self.paths.pop(image_id))
        del self.records[image_id]
        return True
