from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ImageVariantResponse(BaseModel):
    name: str
    width: int
    height: int
    size_bytes: int
    content_type: str
    url: str


class ImageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    title: str | None = None
    description: str | None = None
    content_type: str
    size_bytes: int
    original_size_bytes: int | None = None
    width: int | None = None
    height: int | None = None
    exif_stripped: bool = False
    variants: list[ImageVariantResponse] = Field(default_factory=list)
    url: str
    created_at: datetime
