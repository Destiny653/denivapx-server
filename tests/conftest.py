from collections.abc import Iterator
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main as main_module
from app.api.v1.endpoints import images as images_module
from app.config.database import get_db
from app.config.settings import Settings
from app.models.api_key import ApiKeyRecord
from app.models.organization import OrganizationRecord
from app.services.storage_service import LocalStorageService


@pytest.fixture(scope="session")
def test_engine() -> Iterator[Engine]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def test_storage_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("image-storage")


@pytest.fixture(scope="session")
def client(test_engine: Engine, test_storage_root: Path) -> Iterator[TestClient]:
    original_engine = main_module.engine
    original_storage = images_module._service.storage
    main_module.engine = test_engine
    images_module._service.storage = LocalStorageService(Settings(storage_root=test_storage_root))

    def override_get_db() -> Iterator[Session]:
        with Session(test_engine) as session:
            yield session

    main_module.app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(main_module.app) as test_client:
            yield test_client
    finally:
        main_module.app.dependency_overrides.clear()
        main_module.engine = original_engine
        images_module._service.storage = original_storage


@pytest.fixture
def api_key_headers(client: TestClient, test_engine: Engine) -> dict[str, str]:
    secret = f"test_{uuid4().hex}"
    organization_id = f"org_{uuid4().hex[:16]}"
    with Session(test_engine) as db:
        db.add(
            OrganizationRecord(
                id=organization_id,
                owner_user_id=None,
                name="Test organization",
                slug=f"test-{uuid4().hex[:12]}",
                status="active",
                storage_limit_bytes=5 * 1024**3,
                max_upload_bytes=10 * 1024**2,
                filename_strategy="title",
                created_at=datetime.now(timezone.utc),
            )
        )
        db.add(
            ApiKeyRecord(
                id=str(uuid4()),
                organization_id=organization_id,
                name="Test key",
                key_hash=sha256(secret.encode()).hexdigest(),
                prefix=secret[:16],
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
    return {"Authorization": f"Bearer {secret}"}
