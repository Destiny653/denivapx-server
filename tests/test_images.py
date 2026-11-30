from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.main import settings
from app.models.image import ImageRecord


def test_health(client: TestClient) -> None:
    assert client.get("/health").json()["status"] == "ok"


def test_upload_requires_authentication(client: TestClient) -> None:
    response = client.post("/v1/images", files={"file": ("x.png", b"data", "image/png")})
    assert response.status_code == 401


def test_unknown_api_key_is_rejected(client: TestClient) -> None:
    response = client.get("/v1/images", headers={"Authorization": "Bearer not-a-generated-key"})
    assert response.status_code == 401


def test_dashboard_settings_preflight_allows_patch(client: TestClient) -> None:
    origin = next(value.strip() for value in settings.frontend_origins.split(",") if value.strip())
    response = client.options(
        "/v1/dashboard/settings",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert "PATCH" in response.headers["access-control-allow-methods"]


def test_upload_and_list(client: TestClient, test_engine: Engine, api_key_headers: dict[str, str]) -> None:
    headers = api_key_headers
    response = client.post("/v1/images", headers=headers, files={"file": ("x.png", b"data", "image/png")})
    assert response.status_code == 201
    assert client.get("/v1/images?limit=1&offset=0", headers=headers).json()

    with Session(test_engine) as db:
        record = db.get(ImageRecord, UUID(response.json()["id"]))
        assert record is not None
        assert record.filename == "x.png"
        assert record.size_bytes == 4


def test_list_pagination_parameters_are_bounded(client: TestClient, api_key_headers: dict[str, str]) -> None:
    headers = api_key_headers

    assert client.get("/v1/images?limit=0", headers=headers).status_code == 422
    assert client.get("/v1/images?limit=101", headers=headers).status_code == 422
    assert client.get("/v1/images?offset=-1", headers=headers).status_code == 422
    assert client.get("/v1/images?offset=1000001", headers=headers).status_code == 422


def test_list_pagination_returns_at_most_requested_limit(client: TestClient, api_key_headers: dict[str, str]) -> None:
    headers = api_key_headers
    for filename in ("first.png", "second.png", "third.png"):
        response = client.post("/v1/images", headers=headers, files={"file": (filename, b"data", "image/png")})
        assert response.status_code == 201

    first_page = client.get("/v1/images?limit=2&offset=0", headers=headers)
    second_page = client.get("/v1/images?limit=2&offset=2", headers=headers)

    assert first_page.status_code == 200
    assert second_page.status_code == 200
    assert len(first_page.json()) <= 2
    assert len(second_page.json()) <= 2
    assert {item["id"] for item in first_page.json()}.isdisjoint({item["id"] for item in second_page.json()})


def test_delete_removes_persisted_image_and_file(
    client: TestClient,
    test_engine: Engine,
    test_storage_root: Path,
    api_key_headers: dict[str, str],
) -> None:
    headers = api_key_headers
    response = client.post("/v1/images", headers=headers, files={"file": ("delete.png", b"data", "image/png")})
    assert response.status_code == 201
    image_id = UUID(response.json()["id"])

    with Session(test_engine) as db:
        record = db.get(ImageRecord, image_id)
        assert record is not None
        image_path = test_storage_root / record.object_key
        assert image_path.exists()

    deleted = client.delete(f"/v1/images/{image_id}", headers=headers)
    assert deleted.status_code == 204
    assert not image_path.exists()

    with Session(test_engine) as db:
        assert db.get(ImageRecord, image_id) is None
