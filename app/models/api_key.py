from dataclasses import dataclass
from datetime import datetime


@dataclass
class ApiKeyRecord:
    id: str
    organization_id: str
    key_hash: str
    scopes: tuple[str, ...]
    revoked_at: datetime | None = None
