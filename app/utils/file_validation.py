from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from app.config.settings import Settings


async def validate_upload(file: UploadFile, settings: Settings) -> bytes:
    extension = Path(file.filename or "").suffix.lower().lstrip(".")
    if extension not in settings.allowed_extension_set:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail="File extension is not allowed")
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="File exceeds the configured size limit")
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty")
    return content
