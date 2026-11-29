from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.dependencies import require_api_key
from app.config.database import get_db
from app.config.settings import get_settings
from app.schemas.image import ImageResponse
from app.services.image_service import ImageService
from app.utils.file_validation import validate_upload

router = APIRouter(prefix="/images", tags=["images"])
_service = ImageService(get_settings())


@router.post("", response_model=ImageResponse, status_code=status.HTTP_201_CREATED)
async def upload_image(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    _: str = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> ImageResponse:
    settings = get_settings()
    content = await validate_upload(file, settings)
    return _service.upload(db, "default", file.filename or "upload", file.content_type or "application/octet-stream", content, title, description)


@router.post("/bulk", response_model=list[ImageResponse], status_code=status.HTTP_201_CREATED)
async def upload_images(
    files: list[UploadFile] = File(...),
    title: str | None = Form(default=None),
    description: str | None = Form(default=None),
    _: str = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> list[ImageResponse]:
    settings = get_settings()
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one image is required")
    if len(files) > settings.max_bulk_upload_files:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"A bulk request may contain at most {settings.max_bulk_upload_files} images")
    uploaded: list[ImageResponse] = []
    for file in files:
        content = await validate_upload(file, settings)
        uploaded.append(_service.upload(db, "default", file.filename or "upload", file.content_type or "application/octet-stream", content, title, description))
    return uploaded


@router.get("", response_model=list[ImageResponse])
def list_images(
    limit: int = Query(default=50, ge=1, le=100, description="Maximum number of images to return."),
    offset: int = Query(default=0, ge=0, le=1_000_000, description="Number of matching images to skip."),
    _: str = Depends(require_api_key),
    db: Session = Depends(get_db),
) -> list[ImageResponse]:
    return _service.list(db, limit=limit, offset=offset)


@router.delete("/{image_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_image(image_id: UUID, _: str = Depends(require_api_key), db: Session = Depends(get_db)) -> None:
    if not _service.delete(db, image_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found")
