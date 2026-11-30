from fastapi.testclient import TestClient

def test_bulk_upload_accepts_multiple_images(client: TestClient, api_key_headers: dict[str, str]) -> None:
    headers = api_key_headers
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
