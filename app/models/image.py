from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass
class ImageRecord:
    id: UUID
    organization_id: str
    object_key: str
    filename: str
    size_bytes: int
    content_type: str
    created_at: datetime
