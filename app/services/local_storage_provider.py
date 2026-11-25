"""Local-first storage adapter for the Denivapx Django service.

This module is framework-light on purpose: Django views can call the provider
without coupling upload behavior to a particular cloud vendor.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import BinaryIO, Protocol


@dataclass(frozen=True)
class StoredImage:
    organization_id: str
    image_id: str
    filename: str
    path: Path


class StorageProvider(Protocol):
    """Stable interface shared by local and future cloud providers."""

    def save(self, organization_id: str, image_id: str, filename: str, stream: BinaryIO) -> StoredImage: ...

    def delete(self, stored: StoredImage) -> None: ...

    def public_url(self, stored: StoredImage) -> str: ...


class LocalFilesystemProvider:
    def __init__(self, root: str | Path, public_base_url: str):
        self.root = Path(root)
        self.public_base_url = public_base_url.rstrip("/")

    def _safe_filename(self, filename: str) -> str:
        stem = re.sub(r"[^a-zA-Z0-9._-]+", "-", Path(filename).name).strip(".-")
        return stem or "upload.bin"

    def _safe_segment(self, value: str, prefix: str) -> str:
        segment = re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-_")
        if not segment or segment in {".", ".."}:
            raise ValueError(f"invalid {prefix} path segment")
        return segment

    def save(self, organization_id: str, image_id: str, filename: str, stream: BinaryIO) -> StoredImage:
        safe_name = self._safe_filename(filename)
        safe_org = self._safe_segment(organization_id, "organization")
        safe_image = self._safe_segment(image_id, "image")
        image_dir = self.root / f"org_{safe_org}" / "images" / safe_image
        image_dir.mkdir(parents=True, exist_ok=True)
        target = image_dir / safe_name
        with target.open("wb") as destination:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                destination.write(chunk)
        return StoredImage(safe_org, safe_image, safe_name, target)

    def delete(self, stored: StoredImage) -> None:
        stored.path.unlink(missing_ok=True)
        if stored.path.parent.exists() and not any(stored.path.parent.iterdir()):
            stored.path.parent.rmdir()

    def public_url(self, stored: StoredImage) -> str:
        return f"{self.public_base_url}/org_{stored.organization_id}/images/{stored.image_id}/{stored.filename}"
