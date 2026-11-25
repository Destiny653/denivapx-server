from fastapi.testclient import TestClient

from app.config.settings import get_settings
from app.main import app


client = TestClient(app)


def test_bulk_upload_accepts_multiple_images() -> None:
    headers = {"Authorization": f"Bearer {get_settings().denivapx_api_key}"}
    response = client.post(
        "/v1/images/bulk",
        headers=headers,
        files=[
            ("files", ("one.png", b"one", "image/png")),
            ("files", ("two.png", b"two", "image/png")),
        ],
    )
    assert response.status_code == 201
    assert len(response.json()) == 2
