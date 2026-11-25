from fastapi.testclient import TestClient

from app.main import app
from app.config.settings import get_settings


client = TestClient(app)


def test_health() -> None:
    assert client.get("/health").json()["status"] == "ok"


def test_upload_requires_authentication() -> None:
    response = client.post("/v1/images", files={"file": ("x.png", b"data", "image/png")})
    assert response.status_code == 401


def test_upload_and_list() -> None:
    headers = {"Authorization": f"Bearer {get_settings().denivapx_api_key}"}
    response = client.post("/v1/images", headers=headers, files={"file": ("x.png", b"data", "image/png")})
    assert response.status_code == 201
    assert client.get("/v1/images?limit=1&offset=0", headers=headers).json()


def test_list_pagination_parameters_are_bounded() -> None:
    headers = {"Authorization": f"Bearer {get_settings().denivapx_api_key}"}

    assert client.get("/v1/images?limit=0", headers=headers).status_code == 422
    assert client.get("/v1/images?limit=101", headers=headers).status_code == 422
    assert client.get("/v1/images?offset=-1", headers=headers).status_code == 422
    assert client.get("/v1/images?offset=1000001", headers=headers).status_code == 422


def test_list_pagination_returns_at_most_requested_limit() -> None:
    headers = {"Authorization": f"Bearer {get_settings().denivapx_api_key}"}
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
