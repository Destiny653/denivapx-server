from datetime import datetime, timezone
import json
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.models.image import ImageRecord
from app.models.organization import OrganizationRecord
from app.schemas.image import ImageResponse, ImageVariantResponse
from app.services.image_processor import OptimizationOptions, process_image_bytes
from app.services.storage_service import create_storage_service


def _org_optimization_options(organization: OrganizationRecord | None) -> OptimizationOptions:
    if organization is None:
        return OptimizationOptions()
    return OptimizationOptions(
        auto_convert_format=getattr(organization, "auto_convert_format", "webp") or "webp",
        compression_quality=int(getattr(organization, "compression_quality", 82) or 82),
        lossless=bool(getattr(organization, "lossless", False)),
        max_width=int(getattr(organization, "max_width", 4000) or 4000),
        max_height=int(getattr(organization, "max_height", 4000) or 4000),
        strip_exif=bool(getattr(organization, "strip_exif", True)),
        generate_variants=bool(getattr(organization, "generate_variants", True)),
    )


def parse_stored_variants(variants_json: str | None) -> list[dict[str, object]]:
    if not variants_json:
        return []
    try:
        parsed = json.loads(variants_json)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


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
        organization: OrganizationRecord | None = None,
    ) -> ImageResponse:
        image_id = uuid4()
        options = _org_optimization_options(organization)
        processed = process_image_bytes(content, filename, content_type, options)

        saved_keys: list[str] = []
        relative_path = self.storage.save(
            organization_id,
            image_id,
            processed.filename,
            processed.data,
            processed.content_type,
        )
        saved_keys.append(relative_path)

        stored_variants: list[dict[str, object]] = []
        for variant in processed.variants:
            variant_filename = f"{variant.name}{variant.ext}"
            variant_key = self.storage.save(
                organization_id,
                f"{image_id}-{variant.name}",
                variant_filename,
                variant.data,
                variant.content_type,
            )
            saved_keys.append(variant_key)
            stored_variants.append(
                {
                    "name": variant.name,
                    "object_key": variant_key,
                    "width": variant.width,
                    "height": variant.height,
                    "size_bytes": variant.size_bytes,
                    "content_type": variant.content_type,
                }
            )

        record = ImageRecord(
            id=image_id,
            organization_id=organization_id,
            object_key=relative_path,
            filename=processed.filename,
            title=title,
            description=description,
            size_bytes=processed.optimized_size_bytes,
            original_size_bytes=processed.original_size_bytes,
            width=processed.width or None,
            height=processed.height or None,
            exif_stripped=processed.exif_stripped,
            variants_json=json.dumps(stored_variants) if stored_variants else None,
            content_type=processed.content_type or "application/octet-stream",
            created_at=datetime.now(timezone.utc),
        )
        db.add(record)
        response = self._to_response(record)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            for key in saved_keys:
                try:
                    self.storage.delete(key)
                except Exception:
                    pass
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
        variant_keys = [
            str(item["object_key"])
            for item in parse_stored_variants(record.variants_json)
            if isinstance(item, dict) and item.get("object_key")
        ]
        db.delete(record)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            raise
        self.storage.delete(object_key)
        for vkey in variant_keys:
            try:
                self.storage.delete(vkey)
            except Exception:
                pass
        return True

    def _to_response(self, record: ImageRecord) -> ImageResponse:
        base_url = self.storage.delivery_url(record.object_key, record.id)
        variants: list[ImageVariantResponse] = []
        for item in parse_stored_variants(record.variants_json):
            if not isinstance(item, dict):
                continue
            v_name = str(item.get("name") or "")
            v_key = str(item.get("object_key") or "")
            if not v_name:
                continue
            if self.settings.r2_configured and v_key:
                v_url = self.storage.delivery_url(v_key, record.id)
            else:
                sep = "&" if "?" in base_url else "?"
                v_url = f"{base_url}{sep}variant={v_name}"
            variants.append(
                ImageVariantResponse(
                    name=v_name,
                    width=int(item.get("width") or 0),
                    height=int(item.get("height") or 0),
                    size_bytes=int(item.get("size_bytes") or 0),
                    content_type=str(item.get("content_type") or record.content_type),
                    url=v_url,
                )
            )

        return ImageResponse(
            id=record.id,
            filename=record.filename,
            title=record.title,
            description=record.description,
            content_type=record.content_type,
            size_bytes=record.size_bytes,
            original_size_bytes=record.original_size_bytes,
            width=record.width,
            height=record.height,
            exif_stripped=bool(record.exif_stripped),
            variants=variants,
            url=base_url,
            created_at=record.created_at,
        )
