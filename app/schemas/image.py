from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ImageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    title: str | None = None
    description: str | None = None
    content_type: str
    size_bytes: int
    url: str
    created_at: datetime
