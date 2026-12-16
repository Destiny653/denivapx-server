from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.config.database import Base


class OrganizationRecord(Base):
    __tablename__ = "organizations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_user_id: Mapped[str | None] = mapped_column(String(255), index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    storage_limit_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=5 * 1024**3)
    max_upload_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=10 * 1024**2)
    filename_strategy: Mapped[str] = mapped_column(String(16), nullable=False, default="title")
    auto_convert_format: Mapped[str] = mapped_column(String(16), nullable=False, default="webp")
    compression_quality: Mapped[int] = mapped_column(Integer, nullable=False, default=82)
    lossless: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_width: Mapped[int] = mapped_column(Integer, nullable=False, default=4000)
    max_height: Mapped[int] = mapped_column(Integer, nullable=False, default=4000)
    strip_exif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    generate_variants: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    custom_domain: Mapped[str | None] = mapped_column(String(512), nullable=True)
    require_signed_urls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    url_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=3600)
    cache_control_ttl_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=31_536_000)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
