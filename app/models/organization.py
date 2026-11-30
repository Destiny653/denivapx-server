from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.config.database import Base


class OrganizationRecord(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    storage_limit_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=5 * 1024**3)
    max_upload_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=10 * 1024**2)
    filename_strategy: Mapped[str] = mapped_column(String(16), nullable=False, default="title")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
