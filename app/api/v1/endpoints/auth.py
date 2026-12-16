from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.config.settings import get_settings
from app.services.neon_auth_service import NeonAuthService

router = APIRouter(prefix="/auth", tags=["auth"])


class SignUpRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)


class SignInRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


def _service() -> NeonAuthService:
    return NeonAuthService(get_settings())


def _auth_response(upstream: httpx.Response, *, include_body: bool = False) -> Response:
    if upstream.is_success and not include_body:
        body = b'{"ok":true}'
        media_type = "application/json"
    else:
        body = upstream.content
        media_type = upstream.headers.get("content-type")

    response = Response(content=body, status_code=upstream.status_code, media_type=media_type)
    _forward_cookies(upstream, response)
    return response


def _forward_cookies(upstream: httpx.Response, response: Response) -> None:
    for cookie in upstream.headers.get_list("set-cookie"):
        response.raw_headers.append((b"set-cookie", cookie.encode("latin-1")))


@router.post("/sign-up")
async def sign_up(payload: SignUpRequest, request: Request) -> Response:
    upstream = await _service().request(
        "sign-up/email",
        method="POST",
        request=request,
        json_body={
            "name": payload.name.strip(),
            "email": payload.email.strip(),
            "password": payload.password,
        },
    )
    return _auth_response(upstream)


@router.post("/sign-in")
async def sign_in(payload: SignInRequest, request: Request) -> Response:
    upstream = await _service().request(
        "sign-in/email",
        method="POST",
        request=request,
        json_body={"email": payload.email.strip(), "password": payload.password},
    )
    return _auth_response(upstream)


@router.post("/sign-out")
async def sign_out(request: Request) -> Response:
    upstream = await _service().request("sign-out", method="POST", request=request)
    if upstream.is_success:
        response = JSONResponse(
            content={
                "ok": True,
                "message": "You have been signed out of Denivapx. Your workspace session has been closed securely.",
            },
            status_code=upstream.status_code,
        )
        _forward_cookies(upstream, response)
        return response
    return _auth_response(upstream)


async def authenticated_user(request: Request) -> dict[str, str]:
    upstream = await _service().request("get-session", method="GET", request=request)
    request.state.neon_auth_response = upstream
    if upstream.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    try:
        session_data = upstream.json()
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Neon Auth returned an invalid session response",
        ) from error

    user = session_data.get("user") if isinstance(session_data, dict) else None
    if not isinstance(user, dict):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    email = user.get("email")
    user_id = user.get("id")
    name = user.get("name")
    if not isinstance(email, str) or not isinstance(user_id, str) or not isinstance(name, str):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Neon Auth returned an incomplete user profile")

    is_admin = email.casefold() == get_settings().platform_admin_email.strip().casefold()
    if is_admin and user.get("emailVerified") is not True:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verify the platform-admin email before accessing the dashboard")
    return {
        "id": user_id,
        "email": email,
        "name": name,
        "role": "admin" if is_admin else "organization",
    }


@router.get("/session")
async def current_session(request: Request) -> Any:
    user = await authenticated_user(request)

    response = JSONResponse(
        content={
            "user": user
        }
    )
    upstream = getattr(request.state, "neon_auth_response", None)
    if upstream is not None:
        _forward_cookies(upstream, response)
    return response
