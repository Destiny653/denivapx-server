from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import ApiKeyPrincipal, require_api_key
from app.config.database import get_db
from app.config.settings import get_settings
from app.models.image import ImageRecord
from app.models.organization import OrganizationRecord
from app.schemas.image import ImageResponse
from app.services.image_service import ImageService, parse_stored_variants
from app.utils.file_validation import validate_upload

router = APIRouter(prefix="/images", tags=["images"])
_service = ImageService(get_settings())


@router.post("", response_model=ImageResponse, status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> ImageResponse:
    settings = get_settings()
    organization = db.get(OrganizationRecord, principal.organization_id)
    if organization:
        settings = settings.model_copy(update={"max_upload_bytes": organization.max_upload_bytes})
        used_bytes = db.scalar(
            select(func.coalesce(func.sum(ImageRecord.size_bytes), 0)).where(
                ImageRecord.organization_id == organization.id
            )
        ) or 0
    else:
        used_bytes = 0
    content = await validate_upload(file, settings)
    if organization and used_bytes + len(content) > organization.storage_limit_bytes:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Organization storage limit exceeded")
    return _service.upload(
        db,
        principal.organization_id,
        file.filename or "upload",
        file.content_type or "application/octet-stream",
        content,
        title,
        description,
        organization=organization,
    )


@router.post("/bulk", response_model=list[ImageResponse], status_code=status.HTTP_201_CREATED)
async def upload_images(
    files: list[UploadFile] = File(...),
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> list[ImageResponse]:
    settings = get_settings()
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one image is required")
    if len(files) > settings.max_bulk_upload_files:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=f"A bulk request may contain at most {settings.max_bulk_upload_files} images")
    organization = db.get(OrganizationRecord, principal.organization_id)
    if organization:
        settings = settings.model_copy(update={"max_upload_bytes": organization.max_upload_bytes})
    contents: list[tuple[UploadFile, bytes]] = []
    for file in files:
        content = await validate_upload(file, settings)
        contents.append((file, content))
    if organization:
        used_bytes = db.scalar(
            select(func.coalesce(func.sum(ImageRecord.size_bytes), 0)).where(
                ImageRecord.organization_id == organization.id
            )
        ) or 0
        if used_bytes + sum(len(content) for _, content in contents) > organization.storage_limit_bytes:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Organization storage limit exceeded")
    uploaded: list[ImageResponse] = []
    for file, content in contents:
        uploaded.append(
            _service.upload(
                db,
                principal.organization_id,
                file.filename or "upload",
                file.content_type or "application/octet-stream",
                content,
                title,
                description,
                organization=organization,
            )
        )
    return uploaded


@router.get("", response_model=list[ImageResponse])
def list_images(
    limit: int = Query(default=50, ge=1, le=100, description="Maximum number of images to return."),
    offset: int = Query(default=0, ge=0, le=1_000_000, description="Number of matching images to skip."),
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> list[ImageResponse]:
    return _service.list(db, limit=limit, offset=offset, organization_id=principal.organization_id)


@router.get("/{image_id}/file")
def deliver_image(
    image_id: UUID,
    request: Request,
    v: str | None = Query(default=None),
    variant: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    record = _service.get(db, image_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")

    target_key = record.object_key
    target_content_type = record.content_type
    target_size = record.size_bytes
    variant_tag = "original"

    if variant:
        matched = next(
            (
                item
                for item in parse_stored_variants(record.variants_json)
                if isinstance(item, dict) and item.get("name") == variant
            ),
            None,
        )
        if matched is not None and matched.get("object_key"):
            target_key = str(matched["object_key"])
            target_content_type = str(matched.get("content_type") or record.content_type)
            target_size = int(matched.get("size_bytes") or record.size_bytes)
            variant_tag = variant

    etag = f'"{record.id}-{variant_tag}-{target_size}"'
    cache_control = (
        "public, max-age=31536000, immutable"
        if v
        else "public, max-age=3600, s-maxage=86400, stale-while-revalidate=86400"
    )
    headers = {
        "Cache-Control": cache_control,
        "CDN-Cache-Control": cache_control,
        "Cloudflare-CDN-Cache-Control": cache_control,
        "ETag": etag,
        "Vary": "Origin, Accept",
    }
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    if get_settings().r2_configured:
        return RedirectResponse(
            _service.storage.delivery_url(target_key, record.id),
            status_code=status.HTTP_302_FOUND,
            headers=headers,
        )
    path = _service.storage.file_path(target_key)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image file not found")
    return FileResponse(path, media_type=target_content_type, headers=headers)


@router.post("/bulk/delete")
@router.delete("/bulk")
def bulk_delete_images(
    payload: dict[str, object],
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    raw_ids = payload.get("image_ids") if isinstance(payload, dict) else None
    if raw_ids is None and isinstance(payload, dict):
        raw_ids = payload.get("ids")
    if not isinstance(raw_ids, list) or len(raw_ids) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one image ID in image_ids",
        )
    if len(raw_ids) > 100:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="A bulk delete request may contain at most 100 image IDs",
        )

    seen: set[str] = set()
    unique_ids: list[str] = []
    for item in raw_ids:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                unique_ids.append(cleaned)

    if not unique_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one valid image ID",
        )

    deleted_ids: list[str] = []
    not_found_ids: list[str] = []
    for raw_id in unique_ids:
        try:
            parsed_uuid = UUID(raw_id)
        except ValueError:
            not_found_ids.append(raw_id)
            continue
        if _service.delete(db, parsed_uuid, principal.organization_id):
            deleted_ids.append(raw_id)
        else:
            not_found_ids.append(raw_id)

    return {
        "deleted_ids": deleted_ids,
        "not_found_ids": not_found_ids,
        "deleted_count": len(deleted_ids),
    }


@router.get("/{image_id}", response_model=ImageResponse)
def get_image(
    image_id: UUID,
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> ImageResponse:
    record = _service.get(db, image_id, principal.organization_id)
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")
    return _service._to_response(record)


@router.patch("/{image_id}", response_model=ImageResponse)
async def update_image(
    image_id: UUID,
    request: Request,
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> ImageResponse:
    organization = db.get(OrganizationRecord, principal.organization_id)
    content_type_header = (request.headers.get("content-type") or "").lower()

    title: str | None = None
    title_set = False
    description: str | None = None
    description_set = False
    filename: str | None = None
    file_bytes: bytes | None = None
    file_content_type: str | None = None

    if "multipart/form-data" in content_type_header:
        form = await request.form()
        file_field = form.get("file")
        if isinstance(file_field, UploadFile):
            settings = get_settings()
            if organization:
                settings = settings.model_copy(update={"max_upload_bytes": organization.max_upload_bytes})
            file_bytes = await validate_upload(file_field, settings)
            filename = file_field.filename or None
            file_content_type = file_field.content_type or "application/octet-stream"
        if "title" in form:
            title_set = True
            raw_title = form.get("title")
            title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None
        if "description" in form:
            description_set = True
            raw_desc = form.get("description")
            description = raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else None
        if "filename" in form and isinstance(form.get("filename"), str):
            raw_name = str(form.get("filename")).strip()
            if raw_name:
                filename = raw_name
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload")
        if "title" in body:
            title_set = True
            raw_title = body["title"]
            title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None
        if "description" in body:
            description_set = True
            raw_desc = body["description"]
            description = raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else None
        if "filename" in body and isinstance(body["filename"], str) and body["filename"].strip():
            filename = body["filename"].strip()

    if file_bytes is None and not title_set and not description_set and filename is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one field to update (file, title, description, or filename)",
        )

    updated = _service.update(
        db,
        image_id,
        principal.organization_id,
        title=title,
        title_set=title_set,
        description=description,
        description_set=description_set,
        filename=filename,
        content=file_bytes,
        content_type=file_content_type,
        organization=organization,
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")
    return updated


@router.delete("/{image_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_image(
    image_id: UUID,
    principal: ApiKeyPrincipal = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> None:
    if not _service.delete(db, image_id, principal.organization_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")
