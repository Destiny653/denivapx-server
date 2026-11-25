from fastapi import APIRouter, Depends

from app.api.dependencies import require_api_key

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me")
def current_user(_: str = Depends(require_api_key)) -> dict[str, str]:
    return {"organization_id": "default", "status": "active"}
