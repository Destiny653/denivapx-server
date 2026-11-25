from fastapi import APIRouter

from app.api.v1.endpoints.images import router as images_router
from app.api.v1.endpoints.users import router as users_router

router = APIRouter()
router.include_router(images_router)
router.include_router(users_router)
