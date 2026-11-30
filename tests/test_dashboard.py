from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.v1.endpoints import auth as auth_module
from app.api.v1.endpoints import dashboard as dashboard_module
from app.config.settings import Settings
from app.models.api_key import ApiKeyRecord
from app.models.image import ImageRecord
from app.models.organization import OrganizationRecord


class StubAuthService:
    def __init__(self, user: dict[str, object]):
        self.user = user

    async def request(self, endpoint, *, method, request, json_body=None):
        return httpx.Response(200, json={"user": self.user, "session": {"token": "private"}})


def _session_user(user_id: str, *, name: str = "Live Workspace", email: str | None = None) -> dict[str, object]:
    return {
        "id": user_id,
        "name": name,
        "email": email or f"{user_id}@example.com",
        "emailVerified": True,
    }


def test_dashboard_bootstraps_persistent_workspace_and_one_time_key(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))

    response = client.get("/v1/dashboard", headers={"cookie": "session=session-cookie"})

    assert response.status_code == 200
    result = response.json()
    assert result["organization"]["name"] == "Live Workspace"
    assert result["organization"]["image_count"] == 0
    assert result["one_time_key"].startswith("dvx_live_")
    assert result["api_keys"][0]["prefix"] == result["one_time_key"][:16]
    with Session(test_engine) as db:
        organization = db.scalar(select(OrganizationRecord).where(OrganizationRecord.owner_user_id == user_id))
        assert organization is not None
        key = db.scalar(select(ApiKeyRecord).where(ApiKeyRecord.organization_id == organization.id))
        assert key is not None
        assert key.key_hash == sha256(result["one_time_key"].encode()).hexdigest()


def test_organization_api_key_access_is_scoped_and_metrics_are_live(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))

    first = client.get("/v1/dashboard")
    token = first.json()["one_time_key"]
    organization_id = first.json()["organization"]["id"]
    upload = client.post(
        "/v1/images",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("live.jpg", b"live-image", "image/jpeg")},
    )

    assert upload.status_code == 201
    assert upload.json()["url"].endswith(f"/v1/images/{upload.json()['id']}/file")
    listing = client.get("/v1/images", headers={"Authorization": f"Bearer {token}"})
    assert [image["id"] for image in listing.json()] == [upload.json()["id"]]

    refreshed = client.get("/v1/dashboard")

    assert refreshed.status_code == 200
    result = refreshed.json()
    assert result["one_time_key"] is None
    assert result["metrics"]["image_count"] == 1
    assert result["metrics"]["storage_bytes"] == len(b"live-image")
    assert result["metrics"]["requests_30d"] >= 2
    assert result["recent_requests"]
    with Session(test_engine) as db:
        images = list(db.scalars(select(ImageRecord).where(ImageRecord.organization_id == organization_id)))
        assert len(images) == 1


def test_sdk_upload_enforces_organization_upload_limit(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))
    dashboard = client.get("/v1/dashboard").json()
    organization_id = dashboard["organization"]["id"]
    with Session(test_engine) as db:
        organization = db.get(OrganizationRecord, organization_id)
        assert organization is not None
        organization.max_upload_bytes = 4
        db.commit()

    response = client.post(
        "/v1/images",
        headers={"Authorization": f"Bearer {dashboard['one_time_key']}"},
        files={"file": ("large.png", b"12345", "image/png")},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "File exceeds the configured size limit"


def test_sdk_bulk_upload_enforces_organization_storage_limit(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))
    dashboard = client.get("/v1/dashboard").json()
    organization_id = dashboard["organization"]["id"]
    with Session(test_engine) as db:
        organization = db.get(OrganizationRecord, organization_id)
        assert organization is not None
        organization.storage_limit_bytes = 5
        db.commit()

    response = client.post(
        "/v1/images/bulk",
        headers={"Authorization": f"Bearer {dashboard['one_time_key']}"},
        files=[
            ("files", ("one.png", b"123", "image/png")),
            ("files", ("two.png", b"456", "image/png")),
        ],
    )

    assert response.status_code == 413
    assert response.json()["detail"] == "Organization storage limit exceeded"


def test_revoked_organization_blocks_api_keys(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))
    dashboard = client.get("/v1/dashboard").json()
    with Session(test_engine) as db:
        organization = db.get(OrganizationRecord, dashboard["organization"]["id"])
        assert organization is not None
        organization.status = "suspended"
        db.commit()

    response = client.get(
        "/v1/images",
        headers={"Authorization": f"Bearer {dashboard['one_time_key']}"},
    )

    assert response.status_code == 403


def test_admin_dashboard_includes_live_organization_activity(
    client: TestClient,
    monkeypatch,
) -> None:
    owner_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(owner_id)))
    client.get("/v1/dashboard")

    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user("admin", email="admin@example.com")))
    monkeypatch.setattr(
        auth_module,
        "get_settings",
        lambda: Settings(_env_file=None, platform_admin_email="admin@example.com"),
    )
    response = client.get("/v1/dashboard")

    assert response.status_code == 200
    assert response.json()["recent_requests"]
    assert response.json()["metrics"]["requests_30d"] >= 1


def test_dashboard_upload_persists_uploaded_file_and_metadata(
    client: TestClient,
    test_engine: Engine,
    test_storage_root: Path,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))
    monkeypatch.setattr(
        dashboard_module,
        "get_settings",
        lambda: Settings(_env_file=None, storage_root=test_storage_root),
    )
    organization_id = client.get("/v1/dashboard").json()["organization"]["id"]

    response = client.post(
        "/v1/dashboard/images",
        data={"organization_id": organization_id, "title": "Server image"},
        files=[("files", ("server-image.png", b"image-bytes", "image/png"))],
    )

    assert response.status_code == 201
    image = response.json()[0]
    assert image["title"] == "Server image"
    with Session(test_engine) as db:
        record = db.get(ImageRecord, UUID(image["id"]))
        assert record is not None
        assert (test_storage_root / record.object_key).read_bytes() == b"image-bytes"
