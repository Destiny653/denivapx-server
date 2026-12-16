from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config.settings import Settings
from app.models.image import ImageRecord
from app.models.organization import OrganizationRecord
from app.schemas.image import ImageResponse, ImageVariantResponse
from app.services.image_processor import ON_DEMAND_VARIANT_WIDTHS, OptimizationOptions, process_image_bytes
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

        relative_path = self.storage.save(
            organization_id,
            image_id,
            processed.filename,
            processed.data,
            processed.content_type,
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
            variants_json=None,
            content_type=processed.content_type or "application/octet-stream",
            created_at=datetime.now(timezone.utc),
        )
        db.add(record)
        response = self._to_response(record, organization=organization)
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            try:
                self.storage.delete(relative_path)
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

    def update(
        self,
        db: Session,
        image_id: UUID,
        organization_id: str,
        *,
        title: str | None = None,
        title_set: bool = False,
        description: str | None = None,
        description_set: bool = False,
        filename: str | None = None,
        content: bytes | None = None,
        content_type: str | None = None,
        organization: OrganizationRecord | None = None,
    ) -> ImageResponse | None:
        record = self.get(db, image_id, organization_id)
        if record is None:
            return None

        if title_set:
            record.title = title
        if description_set:
            record.description = description

        old_key = record.object_key
        old_variant_keys = [
            str(item["object_key"])
            for item in parse_stored_variants(record.variants_json)
            if isinstance(item, dict) and item.get("object_key")
        ]
        new_saved_keys: list[str] = []

        if content is not None:
            options = _org_optimization_options(organization)
            processed = process_image_bytes(
                content,
                filename or record.filename,
                content_type or record.content_type,
                options,
            )
            new_key = self.storage.save(
                organization_id,
                record.id,
                processed.filename,
                processed.data,
                processed.content_type,
            )
            new_saved_keys.append(new_key)

            record.object_key = new_key
            record.filename = processed.filename
            record.content_type = processed.content_type or "application/octet-stream"
            record.size_bytes = processed.optimized_size_bytes
            record.original_size_bytes = processed.original_size_bytes
            record.width = processed.width or None
            record.height = processed.height or None
            record.exif_stripped = processed.exif_stripped
            record.variants_json = None
        elif filename is not None and filename.strip():
            record.filename = filename.strip().replace("/", "").replace("\\", "")

        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            for key in new_saved_keys:
                try:
                    self.storage.delete(key)
                except Exception:
                    pass
            raise

        db.refresh(record)
        if content is not None:
            new_key_set = set(new_saved_keys)
            if old_key != record.object_key and old_key not in new_key_set:
                try:
                    self.storage.delete(old_key)
                except Exception:
                    pass
            for old_vkey in old_variant_keys:
                if old_vkey not in new_key_set:
                    try:
                        self.storage.delete(old_vkey)
                    except Exception:
                        pass

        return self._to_response(record, organization=organization)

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

    def _to_response(self, record: ImageRecord, organization: OrganizationRecord | None = None) -> ImageResponse:
        base_url = self.storage.delivery_url(record.object_key, record.id)
        api_base = self.settings.denivapx_base_url.rstrip("/") if self.settings.denivapx_base_url else ""
        stem = Path(record.object_key).stem
        version = stem.rsplit("-", 1)[-1] if "-" in stem else ""
        version_qs = f"&v={version}" if version and len(version) <= 16 else ""

        variants: list[ImageVariantResponse] = []
        variants_enabled = True if organization is None else bool(getattr(organization, "generate_variants", True))
        if variants_enabled and record.content_type != "image/gif" and record.width and record.height:
            for v_name, max_w in ON_DEMAND_VARIANT_WIDTHS.items():
                if record.width <= max_w and v_name != "thumb":
                    continue
                v_w = min(record.width, max_w)
                v_h = max(1, int(round(record.height * (v_w / float(record.width)))))
                v_url = f"{api_base}/v1/images/{record.id}/file?variant={v_name}{version_qs}"
                variants.append(
                    ImageVariantResponse(
                        name=v_name,
                        width=v_w,
                        height=v_h,
                        size_bytes=0,
                        content_type=record.content_type,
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
