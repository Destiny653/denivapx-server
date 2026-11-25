from fastapi import FastAPI

from app.api.v1.router import router as v1_router
from app.config.settings import get_settings

settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.1.0")
app.include_router(v1_router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "denivapx-server"}
