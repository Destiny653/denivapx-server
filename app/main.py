from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from datetime import datetime, timezone
import logging
from time import perf_counter

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.v1.router import router as v1_router
from app.config.database import Base, engine, ensure_schema_columns
from app.config.settings import get_settings
from app.models.request_event import RequestEventRecord

settings = get_settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns(engine)
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip().rstrip("/") for origin in settings.frontend_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.middleware("http")
async def record_workspace_request(request: Request, call_next) -> Response:
    started_at = perf_counter()
    response = await call_next(request)
    organization_id = getattr(request.state, "organization_id", None)
    if organization_id and organization_id != "default" and request.url.path.startswith(settings.api_prefix):
        try:
            with Session(engine) as db:
                db.add(
                    RequestEventRecord(
                        organization_id=organization_id,
                        method=request.method,
                        route=request.url.path,
                        status_code=response.status_code,
                        duration_ms=max(0, int((perf_counter() - started_at) * 1000)),
                        created_at=datetime.now(timezone.utc),
                    )
                )
                db.commit()
        except SQLAlchemyError:
            logger.exception("Could not record API request metrics")
    auth_response = getattr(request.state, "neon_auth_response", None)
    if auth_response is not None and request.url.path != f"{settings.api_prefix}/auth/session":
        for cookie in auth_response.headers.get_list("set-cookie"):
            response.raw_headers.append((b"set-cookie", cookie.encode("latin-1")))
    return response

app.include_router(v1_router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "denivapx-server"}
