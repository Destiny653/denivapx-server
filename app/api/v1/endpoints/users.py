from fastapi import APIRouter, Depends

from app.api.dependencies import ApiKeyPrincipal, require_api_key

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me")
def current_user(principal: ApiKeyPrincipal = Depends(require_api_key)) -> dict[str, str]:
    return {"organization_id": principal.organization_id, "status": "active"}
