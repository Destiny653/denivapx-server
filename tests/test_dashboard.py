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


def test_authenticated_user_can_create_and_select_multiple_workspaces(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))
    first = client.get("/v1/dashboard").json()

    created_workspaces = []
    for index in range(12):
        response = client.post(
            "/v1/dashboard/organizations",
            json={"name": f"Team {index}"},
        )
        assert response.status_code == 201
        created_workspaces.append(response.json())
        assert response.json()["one_time_key"].startswith("dvx_live_")

    selected = client.get(
        f"/v1/dashboard?organization_id={created_workspaces[5]['id']}"
    )

    assert selected.status_code == 200
    result = selected.json()
    assert result["organization"]["id"] == created_workspaces[5]["id"]
    assert {workspace["id"] for workspace in result["organizations"]} == {
        first["organization"]["id"],
        *(workspace["id"] for workspace in created_workspaces),
    }
    with Session(test_engine) as db:
        organizations = list(
            db.scalars(
                select(OrganizationRecord).where(
                    OrganizationRecord.owner_user_id == user_id
                )
            )
        )
        assert len(organizations) == 13
        assert all(workspace.owner_user_id == user_id for workspace in organizations)


def test_users_cannot_access_another_users_workspace(
    client: TestClient,
    monkeypatch,
) -> None:
    owner_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(owner_id)))
    owner_dashboard = client.get("/v1/dashboard").json()
    organization_id = owner_dashboard["organization"]["id"]

    other_user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(other_user_id)))
    assert client.get(f"/v1/dashboard?organization_id={organization_id}").status_code == 404
    assert client.post(
        "/v1/dashboard/api-keys",
        json={"organization_id": organization_id},
    ).status_code == 404
    assert client.patch(
        "/v1/dashboard/settings",
        json={
            "organization_id": organization_id,
            "filename_strategy": "title",
            "max_upload_bytes": 10 * 1024**2,
            "storage_limit_bytes": 5 * 1024**3,
        },
    ).status_code == 404
    assert client.post(
        "/v1/dashboard/images",
        data={"organization_id": organization_id},
        files=[("files", ("foreign.png", b"image-bytes", "image/png"))],
    ).status_code == 404


def test_api_keys_isolate_images_between_workspaces(
    client: TestClient,
    monkeypatch,
) -> None:
    user_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(user_id)))
    first_workspace = client.get("/v1/dashboard").json()
    first_token = first_workspace["one_time_key"]
    second_workspace = client.post(
        "/v1/dashboard/organizations",
        json={"name": "Second private workspace"},
    ).json()
    second_token = second_workspace["one_time_key"]

    first_upload = client.post(
        "/v1/images",
        headers={"Authorization": f"Bearer {first_token}"},
        files={"file": ("first.png", b"first", "image/png")},
    )
    second_upload = client.post(
        "/v1/images",
        headers={"Authorization": f"Bearer {second_token}"},
        files={"file": ("second.png", b"second", "image/png")},
    )

    first_listing = client.get(
        "/v1/images",
        headers={"Authorization": f"Bearer {first_token}"},
    ).json()
    second_listing = client.get(
        "/v1/images",
        headers={"Authorization": f"Bearer {second_token}"},
    ).json()

    assert first_upload.status_code == second_upload.status_code == 201
    assert [image["id"] for image in first_listing] == [first_upload.json()["id"]]
    assert [image["id"] for image in second_listing] == [second_upload.json()["id"]]


def test_admin_created_workspace_is_owned_by_admin_creator(
    client: TestClient,
    test_engine: Engine,
    monkeypatch,
) -> None:
    admin_id = str(uuid4())
    monkeypatch.setattr(auth_module, "_service", lambda: StubAuthService(_session_user(admin_id, email="admin@example.com")))
    monkeypatch.setattr(
        auth_module,
        "get_settings",
        lambda: Settings(_env_file=None, platform_admin_email="admin@example.com"),
    )

    response = client.post("/v1/dashboard/organizations", json={"name": "Admin workspace"})

    assert response.status_code == 201
    with Session(test_engine) as db:
        organization = db.get(OrganizationRecord, response.json()["id"])
        assert organization is not None
        assert organization.owner_user_id == admin_id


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
