from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
from secrets import token_urlsafe
from uuid import UUID, uuid4

import json
from pathlib import Path
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.v1.endpoints.auth import authenticated_user
from app.config.database import get_db
from app.config.settings import get_settings
from app.models.api_key import ApiKeyRecord
from app.models.image import ImageRecord
from app.models.organization import OrganizationRecord
from app.models.request_event import RequestEventRecord
from app.services.image_processor import OptimizationOptions, process_image_bytes
from app.services.image_service import ImageService, parse_stored_variants
from app.services.storage_service import detect_cdn_cache_mode
from app.utils.file_validation import validate_upload

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class CreateOrganizationRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class CreateApiKeyRequest(BaseModel):
    organization_id: str | None = None
    name: str = Field(default="Production key", min_length=1, max_length=255)


class UpdateWorkspaceSettingsRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    organization_id: str | None = None
    filename_strategy: str | None = Field(default=None, pattern="^(title|id)$")
    max_upload_bytes: int | None = Field(default=None, ge=1_048_576, le=52_428_800)
    storage_limit_bytes: int | None = Field(default=None, ge=1_073_741_824, le=53_687_091_200)
    auto_convert_format: str | None = Field(default=None, pattern="^(original|webp|avif|jpeg|png)$")
    compression_quality: int | None = Field(default=None, ge=1, le=100)
    lossless: bool | None = None
    max_width: int | None = Field(default=None, ge=64, le=8192)
    max_height: int | None = Field(default=None, ge=64, le=8192)
    strip_exif: bool | None = None
    generate_variants: bool | None = None
    custom_domain: str | None = Field(default=None, max_length=512)
    require_signed_urls: bool | None = None
    url_ttl_seconds: int | None = Field(default=None, ge=60, le=604_800)
    cache_control_ttl_seconds: int | None = Field(default=None, ge=0, le=31_536_000)


class ReoptimizeImagesRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    organization_id: str | None = None
    auto_convert_format: str | None = Field(default=None, pattern="^(original|webp|avif|jpeg|png)$")
    compression_quality: int | None = Field(default=None, ge=1, le=100)
    lossless: bool | None = None
    max_width: int | None = Field(default=None, ge=64, le=8192)
    max_height: int | None = Field(default=None, ge=64, le=8192)
    strip_exif: bool | None = None
    generate_variants: bool | None = None


def _serialize_settings(organization: OrganizationRecord) -> dict[str, object]:
    app_settings = get_settings()
    custom_domain = getattr(organization, "custom_domain", None)
    return {
        "filename_strategy": organization.filename_strategy,
        "max_upload_bytes": organization.max_upload_bytes,
        "storage_limit_bytes": organization.storage_limit_bytes,
        "auto_convert_format": getattr(organization, "auto_convert_format", "webp") or "webp",
        "compression_quality": int(getattr(organization, "compression_quality", 82) or 82),
        "lossless": bool(getattr(organization, "lossless", False)),
        "max_width": int(getattr(organization, "max_width", 4000) or 4000),
        "max_height": int(getattr(organization, "max_height", 4000) or 4000),
        "strip_exif": bool(getattr(organization, "strip_exif", True)),
        "generate_variants": bool(getattr(organization, "generate_variants", True)),
        "custom_domain": custom_domain,
        "cdn_cache_mode": detect_cdn_cache_mode(custom_domain or app_settings.r2_public_base_url),
        "require_signed_urls": bool(getattr(organization, "require_signed_urls", False)),
        "url_ttl_seconds": int(getattr(organization, "url_ttl_seconds", 3600) or 3600),
        "cache_control_ttl_seconds": int(getattr(organization, "cache_control_ttl_seconds", 31_536_000) if getattr(organization, "cache_control_ttl_seconds", None) is not None else 31_536_000),
        "provider": "Cloudflare R2" if app_settings.r2_configured else "Local filesystem",
        "allowed_extensions": sorted(app_settings.allowed_extension_set),
    }


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") or "workspace"


def _new_api_key(db: Session, organization_id: str, name: str) -> tuple[ApiKeyRecord, str]:
    secret = f"dvx_live_{token_urlsafe(32)}"
    record = ApiKeyRecord(
        id=str(uuid4()),
        organization_id=organization_id,
        name=name,
        key_hash=sha256(secret.encode()).hexdigest(),
        prefix=secret[:16],
        created_at=datetime.now(timezone.utc),
    )
    db.add(record)
    return record, secret


def _organization_json(
    organization: OrganizationRecord,
    image_count: int,
    bytes_used: int,
    last_active: datetime | None,
    active_key_count: int,
) -> dict[str, object]:
    return {
        "id": organization.id,
        "name": organization.name,
        "slug": organization.slug,
        "initials": "".join(part[0] for part in organization.name.split() if part)[:2].upper(),
        "color": "#c4c8c9",
        "status": organization.status,
        "access_key": f"{organization.id} · {active_key_count} active",
        "created": organization.created_at.isoformat(),
        "last_active": last_active.isoformat() if last_active else None,
        "image_count": image_count,
        "storage_used_bytes": bytes_used,
        "storage_limit_bytes": organization.storage_limit_bytes,
    }


def _organization_summaries(
    db: Session,
    organizations: list[OrganizationRecord],
) -> list[dict[str, object]]:
    organization_ids = [organization.id for organization in organizations]
    if not organization_ids:
        return []

    image_stats = {
        organization_id: (image_count, bytes_used)
        for organization_id, image_count, bytes_used in db.execute(
            select(
                ImageRecord.organization_id,
                func.count(ImageRecord.id),
                func.coalesce(func.sum(ImageRecord.size_bytes), 0),
            )
            .where(ImageRecord.organization_id.in_(organization_ids))
            .group_by(ImageRecord.organization_id)
        )
    }
    activity_stats = dict(
        db.execute(
            select(
                RequestEventRecord.organization_id,
                func.max(RequestEventRecord.created_at),
            )
            .where(RequestEventRecord.organization_id.in_(organization_ids))
            .group_by(RequestEventRecord.organization_id)
        ).all()
    )
    key_stats = dict(
        db.execute(
            select(ApiKeyRecord.organization_id, func.count(ApiKeyRecord.id))
            .where(
                ApiKeyRecord.organization_id.in_(organization_ids),
                ApiKeyRecord.revoked_at.is_(None),
            )
            .group_by(ApiKeyRecord.organization_id)
        ).all()
    )

    return [
        _organization_json(
            organization,
            *image_stats.get(organization.id, (0, 0)),
            activity_stats.get(organization.id),
            key_stats.get(organization.id, 0),
        )
        for organization in organizations
    ]


def _get_workspace(
    db: Session,
    user: dict[str, str],
    organization_id: str | None,
) -> tuple[OrganizationRecord | None, str | None]:
    if user["role"] == "admin":
        if organization_id is None:
            return None, None
        organization = db.get(OrganizationRecord, organization_id)
        if organization is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
        return organization, None

    organizations_query = select(OrganizationRecord).where(
        OrganizationRecord.owner_user_id == user["id"]
    )
    if organization_id is not None:
        organization = db.scalar(
            organizations_query.where(OrganizationRecord.id == organization_id)
        )
        if organization is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
        return organization, None

    organization = db.scalar(
        organizations_query.order_by(OrganizationRecord.created_at.desc(), OrganizationRecord.id)
    )
    if organization is not None:
        return organization, None

    bootstrap_id = f"org_{sha256(user['id'].encode()).hexdigest()[:32]}"
    organization = OrganizationRecord(
        id=bootstrap_id,
        owner_user_id=user["id"],
        name=user["name"].strip() or user["email"].split("@")[0],
        slug=f"{_slug(user['name'])}-{uuid4().hex[:12]}",
        status="active",
        storage_limit_bytes=5 * 1024**3,
        max_upload_bytes=get_settings().max_upload_bytes,
        filename_strategy="title",
        created_at=datetime.now(timezone.utc),
    )
    db.add(organization)
    db.flush()
    _, one_time_key = _new_api_key(db, organization.id, "Initial organization key")
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        organization = db.get(OrganizationRecord, bootstrap_id)
        if organization is None:
            raise
        return organization, None
    db.refresh(organization)
    return organization, one_time_key


@router.get("")
async def dashboard_data(
    request: Request,
    organization_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = await authenticated_user(request)
    selected, one_time_key = _get_workspace(db, user, organization_id)
    if selected:
        request.state.organization_id = selected.id
    organizations: list[OrganizationRecord]
    if user["role"] == "admin":
        organizations = list(db.scalars(select(OrganizationRecord).order_by(OrganizationRecord.created_at.desc())))
    else:
        organizations = list(
            db.scalars(
                select(OrganizationRecord)
                .where(OrganizationRecord.owner_user_id == user["id"])
                .order_by(OrganizationRecord.created_at.desc(), OrganizationRecord.id)
            )
        )

    if user["role"] == "admin" and selected is None:
        organization_ids = [organization.id for organization in organizations]
        image_count, storage_bytes = db.execute(
            select(func.count(ImageRecord.id), func.coalesce(func.sum(ImageRecord.size_bytes), 0)).where(
                ImageRecord.organization_id.in_(organization_ids)
            )
        ).one() if organization_ids else (0, 0)
        image_rows: list[ImageRecord] = []
        keys: list[ApiKeyRecord] = []
        settings_payload = None
    else:
        assert selected is not None
        image_count, storage_bytes = db.execute(
            select(func.count(ImageRecord.id), func.coalesce(func.sum(ImageRecord.size_bytes), 0)).where(
                ImageRecord.organization_id == selected.id
            )
        ).one()
        image_rows = list(
            db.scalars(
                select(ImageRecord)
                .where(ImageRecord.organization_id == selected.id)
                .order_by(ImageRecord.created_at.desc())
                .limit(100)
            )
        )
        keys = list(
            db.scalars(
                select(ApiKeyRecord)
                .where(ApiKeyRecord.organization_id == selected.id)
                .order_by(ApiKeyRecord.created_at.desc())
            )
        )
        settings_payload = _serialize_settings(selected)

    summaries = _organization_summaries(db, organizations)
    key_count = sum(key.revoked_at is None for key in keys)
    event_scope = None
    if selected:
        event_scope = RequestEventRecord.organization_id == selected.id
    elif user["role"] == "admin" and organizations:
        event_scope = RequestEventRecord.organization_id.in_(
            [organization.id for organization in organizations]
        )
    recent_requests = []
    if event_scope is not None:
        events = db.scalars(
            select(RequestEventRecord)
            .where(event_scope)
            .order_by(RequestEventRecord.created_at.desc())
            .limit(8)
        )
        recent_requests = [
            {
                "method": event.method,
                "route": event.route,
                "status": event.status_code,
                "duration_ms": event.duration_ms,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ]
    image_service = ImageService(get_settings())
    selected_summary = next(
        (summary for summary in summaries if summary["id"] == selected.id),
        None,
    ) if selected else None
    return {
        "user": user,
        "organization": selected_summary,
        "organizations": summaries,
        "images": [
            image_service._to_response(record).model_dump(mode="json")
            for record in image_rows
        ],
        "api_keys": [
            {
                "id": key.id,
                "name": key.name,
                "prefix": key.prefix,
                "created_at": key.created_at.isoformat(),
                "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
                "revoked": key.revoked_at is not None,
            }
            for key in keys
        ],
        "settings": settings_payload,
        "storage_provider": "Cloudflare R2" if get_settings().r2_configured else "Local filesystem",
        "metrics": {
            "image_count": image_count,
            "storage_bytes": storage_bytes,
            "active_api_keys": key_count if selected else (
                db.scalar(
                    select(func.count(ApiKeyRecord.id)).where(
                        ApiKeyRecord.organization_id.in_(
                            [organization.id for organization in organizations]
                        ),
                        ApiKeyRecord.revoked_at.is_(None),
                    )
                ) or 0
            ),
            "requests_30d": db.scalar(
                select(func.count(RequestEventRecord.id)).where(
                    RequestEventRecord.organization_id == selected.id if selected else RequestEventRecord.organization_id.is_not(None),
                    RequestEventRecord.created_at >= datetime.now(timezone.utc) - timedelta(days=30),
                )
            ) or 0,
        },
        "recent_requests": recent_requests,
        "one_time_key": one_time_key,
    }


@router.post("/organizations", status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: CreateOrganizationRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = await authenticated_user(request)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Organization name is required")
    organization = OrganizationRecord(
        id=f"org_{uuid4().hex[:16]}",
        owner_user_id=user["id"],
        name=name,
        slug=f"{_slug(name)}-{uuid4().hex[:6]}",
        status="active",
        storage_limit_bytes=5 * 1024**3,
        max_upload_bytes=get_settings().max_upload_bytes,
        filename_strategy="title",
        created_at=datetime.now(timezone.utc),
    )
    request.state.organization_id = organization.id
    db.add(organization)
    db.flush()
    key, raw_key = _new_api_key(db, organization.id, "Initial organization key")
    db.commit()
    db.refresh(organization)
    summary = _organization_summaries(db, [organization])[0]
    summary["one_time_key"] = raw_key
    return summary


@router.post("/api-keys", status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: CreateApiKeyRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    user = await authenticated_user(request)
    organization, _ = _get_workspace(db, user, payload.organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an organization before creating a key")
    request.state.organization_id = organization.id
    key, raw_key = _new_api_key(db, organization.id, payload.name.strip())
    db.commit()
    return {"id": key.id, "name": key.name, "prefix": key.prefix, "token": raw_key}


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: str,
    request: Request,
    organization_id: str | None = None,
    db: Session = Depends(get_db),
) -> None:
    user = await authenticated_user(request)
    organization, _ = _get_workspace(db, user, organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an organization before revoking a key")
    request.state.organization_id = organization.id
    key = db.scalar(
        select(ApiKeyRecord).where(
            ApiKeyRecord.id == key_id,
            ApiKeyRecord.organization_id == organization.id,
        )
    )
    if key is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    key.revoked_at = datetime.now(timezone.utc)
    db.commit()


@router.patch("/settings")
async def update_workspace_settings(
    payload: UpdateWorkspaceSettingsRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    user = await authenticated_user(request)
    organization, _ = _get_workspace(db, user, payload.organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an organization before updating settings")
    request.state.organization_id = organization.id
    used_bytes = db.scalar(
        select(func.coalesce(func.sum(ImageRecord.size_bytes), 0)).where(
            ImageRecord.organization_id == organization.id
        )
    ) or 0
    if payload.storage_limit_bytes is not None:
        if payload.storage_limit_bytes < used_bytes:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Storage limit cannot be lower than current usage")
        organization.storage_limit_bytes = payload.storage_limit_bytes
    if payload.filename_strategy is not None:
        organization.filename_strategy = payload.filename_strategy
    if payload.max_upload_bytes is not None:
        organization.max_upload_bytes = payload.max_upload_bytes
    if payload.auto_convert_format is not None:
        organization.auto_convert_format = payload.auto_convert_format
    if payload.compression_quality is not None:
        organization.compression_quality = payload.compression_quality
    if payload.lossless is not None:
        organization.lossless = payload.lossless
    if payload.max_width is not None:
        organization.max_width = payload.max_width
    if payload.max_height is not None:
        organization.max_height = payload.max_height
    if payload.strip_exif is not None:
        organization.strip_exif = payload.strip_exif
    if payload.generate_variants is not None:
        organization.generate_variants = payload.generate_variants
    if "custom_domain" in payload.model_fields_set:
        cleaned_domain = payload.custom_domain.strip().rstrip("/") if payload.custom_domain else None
        organization.custom_domain = cleaned_domain or None
    if payload.require_signed_urls is not None:
        organization.require_signed_urls = payload.require_signed_urls
    if payload.url_ttl_seconds is not None:
        organization.url_ttl_seconds = payload.url_ttl_seconds
    if payload.cache_control_ttl_seconds is not None:
        organization.cache_control_ttl_seconds = payload.cache_control_ttl_seconds
    db.commit()
    db.refresh(organization)
    return _serialize_settings(organization)


@router.post("/images", status_code=status.HTTP_201_CREATED)
async def dashboard_upload_images(
    request: Request,
    files: list[UploadFile] = File(...),
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    organization_id: str | None = Form(default=None),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    user = await authenticated_user(request)
    organization, _ = _get_workspace(db, user, organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an organization before uploading images")
    request.state.organization_id = organization.id
    settings = get_settings()
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one image is required")
    if len(files) > settings.max_bulk_upload_files:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=f"A bulk request may contain at most {settings.max_bulk_upload_files} images")
    upload_settings = settings.model_copy(update={"max_upload_bytes": organization.max_upload_bytes})
    contents: list[tuple[UploadFile, bytes]] = []
    for uploaded_file in files:
        contents.append((uploaded_file, await validate_upload(uploaded_file, upload_settings)))
    uploaded_bytes = sum(len(content) for _, content in contents)
    current_bytes = db.scalar(
        select(func.coalesce(func.sum(ImageRecord.size_bytes), 0)).where(
            ImageRecord.organization_id == organization.id
        )
    ) or 0
    if current_bytes + uploaded_bytes > organization.storage_limit_bytes:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Organization storage limit exceeded")
    image_service = ImageService(settings)
    images = [
        image_service.upload(
            db,
            organization.id,
            uploaded_file.filename or "upload",
            uploaded_file.content_type or "application/octet-stream",
            content,
            title,
            description,
            organization=organization,
        )
        for uploaded_file, content in contents
    ]
    return [image.model_dump(mode="json") for image in images]


@router.post("/images/reoptimize")
async def dashboard_reoptimize_images(
    request: Request,
    payload: ReoptimizeImagesRequest | None = None,
    organization_id: str | None = None,
    db: Session = Depends(get_db),
) -> dict[str, int]:
    user = await authenticated_user(request)
    target_org_id = (payload.organization_id if payload and payload.organization_id else organization_id)
    organization, _ = _get_workspace(db, user, target_org_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an organization first")
    request.state.organization_id = organization.id

    options = OptimizationOptions(
        auto_convert_format=(payload.auto_convert_format if payload and payload.auto_convert_format is not None else getattr(organization, "auto_convert_format", "webp")),
        compression_quality=(payload.compression_quality if payload and payload.compression_quality is not None else int(getattr(organization, "compression_quality", 82))),
        lossless=(payload.lossless if payload and payload.lossless is not None else bool(getattr(organization, "lossless", False))),
        max_width=(payload.max_width if payload and payload.max_width is not None else int(getattr(organization, "max_width", 4000))),
        max_height=(payload.max_height if payload and payload.max_height is not None else int(getattr(organization, "max_height", 4000))),
        strip_exif=(payload.strip_exif if payload and payload.strip_exif is not None else bool(getattr(organization, "strip_exif", True))),
        generate_variants=(payload.generate_variants if payload and payload.generate_variants is not None else bool(getattr(organization, "generate_variants", True))),
    )

    image_service = ImageService(get_settings())
    records = list(
        db.scalars(
            select(ImageRecord).where(ImageRecord.organization_id == organization.id)
        )
    )

    updated_count = 0
    for record in records:
        try:
            raw_bytes = image_service.storage.read(record.object_key)
        except Exception:
            continue

        processed = process_image_bytes(raw_bytes, record.filename, record.content_type, options)

        old_key = record.object_key
        old_variant_keys = [
            str(item["object_key"])
            for item in parse_stored_variants(record.variants_json)
            if isinstance(item, dict) and item.get("object_key")
        ]

        new_key = image_service.storage.save(
            organization.id,
            record.id,
            processed.filename,
            processed.data,
            processed.content_type,
        )

        new_stored_variants: list[dict[str, object]] = []
        for variant in processed.variants:
            variant_key = image_service.storage.save(
                organization.id,
                f"{record.id}-{variant.name}",
                f"{variant.name}{variant.ext}",
                variant.data,
                variant.content_type,
            )
            new_stored_variants.append(
                {
                    "name": variant.name,
                    "object_key": variant_key,
                    "width": variant.width,
                    "height": variant.height,
                    "size_bytes": variant.size_bytes,
                    "content_type": variant.content_type,
                }
            )

        record.object_key = new_key
        record.filename = processed.filename
        record.content_type = processed.content_type
        record.size_bytes = processed.optimized_size_bytes
        if record.original_size_bytes is None:
            record.original_size_bytes = processed.original_size_bytes
        record.width = processed.width or record.width
        record.height = processed.height or record.height
        record.exif_stripped = processed.exif_stripped
        record.variants_json = json.dumps(new_stored_variants) if new_stored_variants else None

        if old_key != new_key:
            try:
                image_service.storage.delete(old_key)
            except Exception:
                pass
        new_variant_key_set = {str(v["object_key"]) for v in new_stored_variants}
        for old_vkey in old_variant_keys:
            if old_vkey not in new_variant_key_set:
                try:
                    image_service.storage.delete(old_vkey)
                except Exception:
                    pass
        updated_count += 1

    db.commit()
    return {"updated_count": updated_count}


@router.delete("/images/{image_id}", status_code=status.HTTP_204_NO_CONTENT)
async def dashboard_delete_image(
    image_id: UUID,
    request: Request,
    organization_id: str | None = None,
    db: Session = Depends(get_db),
) -> None:
    user = await authenticated_user(request)
    organization, _ = _get_workspace(db, user, organization_id)
    if organization is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select an organization before deleting images")
    request.state.organization_id = organization.id
    if not ImageService(get_settings()).delete(db, image_id, organization.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")
