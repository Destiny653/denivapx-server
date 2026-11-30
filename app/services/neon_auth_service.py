import httpx
from fastapi import HTTPException, Request, status

from app.config.settings import Settings


class NeonAuthService:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def request(
        self,
        endpoint: str,
        *,
        method: str,
        request: Request,
        json_body: dict[str, str] | None = None,
    ) -> httpx.Response:
        base_url = (self.settings.neon_auth_base_url or "").strip().rstrip("/")
        if not base_url:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Neon Auth is not configured on the API server",
            )

        headers: dict[str, str] = {}
        cookie = request.headers.get("cookie")
        origin = request.headers.get("origin")
        allowed_origins = {
            allowed.strip().rstrip("/")
            for allowed in self.settings.frontend_origins.split(",")
            if allowed.strip()
        }
        if origin and origin.rstrip("/") not in allowed_origins:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This frontend origin is not allowed to use authentication",
            )
        if cookie:
            headers["Cookie"] = cookie
        if origin:
            headers["Origin"] = origin

        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                return await client.request(
                    method,
                    f"{base_url}/{endpoint}",
                    headers=headers,
                    json=json_body,
                )
        except httpx.RequestError as error:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unable to reach Neon Auth",
            ) from error
