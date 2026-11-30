from pathlib import Path

from app.config.settings import Settings


def test_relative_storage_root_uses_writable_vercel_tmp_directory(monkeypatch) -> None:
    monkeypatch.setenv("VERCEL", "1")

    settings = Settings(_env_file=None)

    assert settings.storage_root == Path("/tmp/denivapx-storage/storage")


def test_absolute_storage_root_is_preserved_on_vercel(monkeypatch) -> None:
    monkeypatch.setenv("VERCEL", "1")

    settings = Settings(_env_file=None, storage_root=Path("/mnt/persistent-storage"))

    assert settings.storage_root == Path("/mnt/persistent-storage")
