import httpx
from fastapi.testclient import TestClient

from app.api.v1.endpoints import auth as auth_module
from app.config.settings import Settings
from app.services.neon_auth_service import NeonAuthService


class StubNeonAuthService:
    def __init__(self, response: httpx.Response):
        self.response = response
        self.calls: list[tuple[str, str, dict[str, str] | None, str | None]] = []

    async def request(self, endpoint, *, method, request, json_body=None):
        self.calls.append((endpoint, method, json_body, request.headers.get("cookie")))
        return self.response


def test_sign_in_proxies_credentials_without_returning_upstream_token(
    client: TestClient,
    monkeypatch,
) -> None:
    service = StubNeonAuthService(
        httpx.Response(
            200,
            json={"token": "upstream-session-secret", "user": {"id": "user-1"}},
            headers={"set-cookie": "better-auth.session_token=session-secret; Path=/; HttpOnly"},
        )
    )
    monkeypatch.setattr(auth_module, "_service", lambda: service)

    response = client.post(
        "/v1/auth/sign-in",
        headers={"origin": "http://localhost:3000"},
        json={"email": "user@example.com", "password": "valid-password"},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert "upstream-session-secret" not in response.text
    assert "better-auth.session_token=session-secret" in response.headers["set-cookie"]
    assert service.calls == [
        ("sign-in/email", "POST", {"email": "user@example.com", "password": "valid-password"}, None)
    ]


def test_sign_up_forwards_organization_name_and_returns_only_success(
    client: TestClient,
    monkeypatch,
) -> None:
    service = StubNeonAuthService(httpx.Response(200, json={"token": "sensitive"}))
    monkeypatch.setattr(auth_module, "_service", lambda: service)

    response = client.post(
        "/v1/auth/sign-up",
        json={"name": "  Acme Studio  ", "email": "owner@example.com", "password": "valid-password"},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert service.calls[0][:3] == (
        "sign-up/email",
        "POST",
        {"name": "Acme Studio", "email": "owner@example.com", "password": "valid-password"},
    )


def test_session_returns_server_assigned_platform_admin_role(
    client: TestClient,
    monkeypatch,
) -> None:
    service = StubNeonAuthService(
        httpx.Response(
            200,
            json={
                "user": {
                    "id": "user-1",
                    "name": "Denivapx Admin",
                    "email": "FOKUNDEM653@gmail.com",
                    "emailVerified": True,
                },
                "session": {"token": "must-not-be-returned"},
            },
            headers={"set-cookie": "better-auth.session_token=renewed-secret; Path=/; HttpOnly"},
        )
    )
    monkeypatch.setattr(auth_module, "_service", lambda: service)
    monkeypatch.setattr(auth_module, "get_settings", lambda: Settings(platform_admin_email="fokundem653@gmail.com"))

    response = client.get("/v1/auth/session", headers={"cookie": "better-auth.session_token=session-secret"})

    assert response.status_code == 200
    assert response.json() == {
        "user": {
            "id": "user-1",
            "email": "FOKUNDEM653@gmail.com",
            "name": "Denivapx Admin",
            "role": "admin",
        }
    }
    assert "must-not-be-returned" not in response.text
    assert "better-auth.session_token=renewed-secret" in response.headers["set-cookie"]
    assert service.calls[0][3] == "better-auth.session_token=session-secret"


def test_session_rejects_unverified_platform_admin(client: TestClient, monkeypatch) -> None:
    service = StubNeonAuthService(
        httpx.Response(
            200,
            json={
                "user": {
                    "id": "user-1",
                    "name": "Denivapx Admin",
                    "email": "fokundem653@gmail.com",
                    "emailVerified": False,
                }
            },
        )
    )
    monkeypatch.setattr(auth_module, "_service", lambda: service)

    response = client.get("/v1/auth/session")

    assert response.status_code == 403
    assert "Verify the platform-admin email" in response.json()["detail"]


def test_session_requires_authentication(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(auth_module, "_service", lambda: StubNeonAuthService(httpx.Response(200, content=b"null")))

    response = client.get("/v1/auth/session")

    assert response.status_code == 401


def test_sign_in_preserves_neon_auth_error_status_and_body(client: TestClient, monkeypatch) -> None:
    service = StubNeonAuthService(
        httpx.Response(401, json={"message": "Invalid email or password"})
    )
    monkeypatch.setattr(auth_module, "_service", lambda: service)

    response = client.post(
        "/v1/auth/sign-in",
        json={"email": "user@example.com", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json() == {"message": "Invalid email or password"}


def test_auth_endpoint_reports_missing_neon_configuration(client: TestClient, monkeypatch) -> None:
    service = NeonAuthService(Settings(neon_auth_base_url=None))
    monkeypatch.setattr(auth_module, "_service", lambda: service)

    response = client.get("/v1/auth/session")

    assert response.status_code == 503
    assert response.json()["detail"] == "Neon Auth is not configured on the API server"


def test_auth_rejects_untrusted_origin_before_proxying(client: TestClient, monkeypatch) -> None:
    service = NeonAuthService(
        Settings(
            neon_auth_base_url="https://auth.example.com",
            frontend_origins="https://app.example.com",
        )
    )
    monkeypatch.setattr(auth_module, "_service", lambda: service)

    response = client.get(
        "/v1/auth/session",
        headers={"origin": "https://attacker.example"},
    )

    assert response.status_code == 403


def test_auth_endpoints_allow_credentials_for_configured_frontend(client: TestClient) -> None:
    response = client.options(
        "/v1/auth/sign-in",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert response.headers["access-control-allow-credentials"] == "true"
