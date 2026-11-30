from uuid import uuid4

from app.config.settings import Settings
from app.services.storage_service import CloudflareR2StorageService, LocalStorageService, create_storage_service


class StubS3Client:
    def __init__(self) -> None:
        self.put_object_args: dict[str, object] | None = None

    def put_object(self, **kwargs: object) -> None:
        self.put_object_args = kwargs


def test_storage_service_uses_r2_when_fully_configured(monkeypatch) -> None:
    client = StubS3Client()
    monkeypatch.setattr("app.services.storage_service.boto3.client", lambda *args, **kwargs: client)
    settings = Settings(
        _env_file=None,
        r2_account_id="account",
        r2_access_key_id="access",
        r2_secret_access_key="secret",
        r2_bucket_name="images",
        r2_endpoint_url="https://account.r2.cloudflarestorage.com",
        r2_public_base_url="https://images.example.com",
    )

    storage = create_storage_service(settings)

    assert isinstance(storage, CloudflareR2StorageService)
    key = storage.save("org_live", uuid4(), "image.png", b"image-bytes", "image/png")
    assert client.put_object_args is not None
    assert client.put_object_args["Bucket"] == "images"
    assert client.put_object_args["Body"] == b"image-bytes"
    assert client.put_object_args["ContentType"] == "image/png"
    assert storage.delivery_url(key, uuid4()).startswith("https://images.example.com/")


def test_storage_service_uses_local_storage_without_complete_r2_settings(tmp_path) -> None:
    storage = create_storage_service(Settings(_env_file=None, storage_root=tmp_path))

    assert isinstance(storage, LocalStorageService)
