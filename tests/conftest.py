from collections.abc import Iterator
from pathlib import Path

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
