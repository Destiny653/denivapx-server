from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.models.image import ImageRecord
from app.schemas.image import ImageResponse
from app.services.storage_service import create_storage_service


class ImageService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.storage = create_storage_service(settings)

    def upload(
        self,
        db: Session,
        organization_id: str,
        filename: str,
        content_type: str,
        content: bytes,
        title: str | None,
        description: str | None,
    ) -> ImageResponse:
        image_id = uuid4()
        relative_path = self.storage.save(organization_id, image_id, filename, content, content_type)
        record = ImageRecord(
            id=image_id,
            organization_id=organization_id,
            object_key=relative_path,
            filename=filename,
            title=title,
            description=description,
            size_bytes=len(content),
            content_type=content_type or "application/octet-stream",
            created_at=datetime.now(timezone.utc),
        )
        db.add(record)
        response = self._to_response(record)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            self.storage.delete(relative_path)
            raise
        return response

    def list(
        self,
        db: Session,
        limit: int = 50,
        offset: int = 0,
        organization_id: str = "default",
    ) -> list[ImageResponse]:
        records = db.scalars(
            select(ImageRecord)
            .where(ImageRecord.organization_id == organization_id)
            .order_by(ImageRecord.created_at.desc(), ImageRecord.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return [self._to_response(record) for record in records]

    def get(self, db: Session, image_id: UUID, organization_id: str | None = None) -> ImageRecord | None:
        query = select(ImageRecord).where(ImageRecord.id == image_id)
        if organization_id is not None:
            query = query.where(ImageRecord.organization_id == organization_id)
        return db.scalar(query)

    def delete(self, db: Session, image_id: UUID, organization_id: str | None = None) -> bool:
        record = self.get(db, image_id, organization_id)
        if record is None:
            return False
        object_key = record.object_key
        db.delete(record)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise
        self.storage.delete(object_key)
        return True

    def _to_response(self, record: ImageRecord) -> ImageResponse:
        return ImageResponse(
            id=record.id,
            filename=record.filename,
            title=record.title,
            description=record.description,
            content_type=record.content_type,
            size_bytes=record.size_bytes,
            url=self.storage.delivery_url(record.object_key, record.id),
            created_at=record.created_at,
        )
