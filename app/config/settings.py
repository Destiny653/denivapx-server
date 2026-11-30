from functools import lru_cache
import os
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Denivapx Server"
    api_prefix: str = "/v1"
    denivapx_base_url: str | None = None
    database_url: str = "sqlite:///./denivapx.db"
    neon_auth_base_url: str | None = None
    platform_admin_email: str = "fokundem653@gmail.com"
    frontend_origins: str = "http://localhost:3000"
    storage_root: Path = Field(default=Path("./storage"), validate_default=True)
    max_upload_bytes: int = 10 * 1024 * 1024
    max_bulk_upload_files: int = 20
    allowed_extensions: str = "jpg,jpeg,png,gif,webp"
    r2_account_id: str | None = None
    r2_access_key_id: str | None = None
    r2_secret_access_key: str | None = None
    r2_bucket_name: str | None = None
    r2_endpoint_url: str | None = None
    r2_public_base_url: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("storage_root")
    @classmethod
    def use_writable_vercel_directory(cls, value: Path) -> Path:
        if os.getenv("VERCEL") == "1" and not value.is_absolute():
            return Path("/tmp/denivapx-storage") / value
        return value

    @property
    def r2_configured(self) -> bool:
        return all(
            value and value.strip()
            for value in (
                self.r2_account_id,
                self.r2_access_key_id,
                self.r2_secret_access_key,
                self.r2_bucket_name,
                self.r2_endpoint_url,
            )
        )

    @property
    def allowed_extension_set(self) -> set[str]:
        return {item.strip().lower().lstrip(".") for item in self.allowed_extensions.split(",") if item.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
