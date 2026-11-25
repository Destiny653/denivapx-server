from pathlib import Path
from uuid import UUID

from app.config.settings import Settings


class LocalStorageService:
    def __init__(self, settings: Settings):
        self.root = settings.storage_root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, organization_id: str, image_id: UUID, filename: str, content: bytes) -> str:
        directory = self.root / organization_id
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{image_id}{Path(filename).suffix.lower()}"
        target.write_bytes(content)
        return str(target.relative_to(self.root))

    def delete(self, relative_path: str) -> None:
        target = self.root / relative_path
        if target.exists():
            target.unlink()
