from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config.database import get_db
from app.config.settings import get_settings
from app.models.api_key import ApiKeyRecord
from app.models.organization import OrganizationRecord


@dataclass(frozen=True)
class ApiKeyPrincipal:
    organization_id: str
    key_id: str | None


def require_api_key(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> ApiKeyPrincipal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Bearer token required")
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    record = db.scalar(
        select(ApiKeyRecord).where(
            ApiKeyRecord.key_hash == sha256(token.encode()).hexdigest(),
            ApiKeyRecord.revoked_at.is_(None),
        )
    )
    if record:
        organization = db.get(OrganizationRecord, record.organization_id)
        if organization is None or organization.status != "active":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Organization is not active")
        record.last_used_at = datetime.now(timezone.utc)
        principal = ApiKeyPrincipal(record.organization_id, record.id)
        db.commit()
    else:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    request.state.organization_id = principal.organization_id
    return principal
