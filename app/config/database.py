from collections.abc import Generator
import logging

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config.settings import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


def normalize_database_url(value: str) -> URL:
    url = make_url(value)
    if url.get_backend_name() in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")
    return url


settings = get_settings()
database_url = normalize_database_url(settings.database_url)
connect_args = {"check_same_thread": False} if database_url.get_backend_name() == "sqlite" else {}
engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


_MIGRATION_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "organizations": [
        ("auto_convert_format", "VARCHAR(16) NOT NULL DEFAULT 'webp'"),
        ("compression_quality", "INTEGER NOT NULL DEFAULT 82"),
        ("lossless", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("max_width", "INTEGER NOT NULL DEFAULT 4000"),
        ("max_height", "INTEGER NOT NULL DEFAULT 4000"),
        ("strip_exif", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("generate_variants", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("custom_domain", "VARCHAR(512)"),
        ("require_signed_urls", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("url_ttl_seconds", "INTEGER NOT NULL DEFAULT 3600"),
        ("cache_control_ttl_seconds", "INTEGER NOT NULL DEFAULT 31536000"),
    ],
    "images": [
        ("original_size_bytes", "INTEGER"),
        ("width", "INTEGER"),
        ("height", "INTEGER"),
        ("exif_stripped", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("variants_json", "TEXT"),
    ],
}


def ensure_schema_columns(target_engine: Engine) -> None:
    """Safely add newly introduced settings/image columns to existing databases."""
    inspector = inspect(target_engine)
    existing_tables = set(inspector.get_table_names())
    with target_engine.begin() as connection:
        for table_name, columns in _MIGRATION_COLUMNS.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, col_ddl in columns:
                if col_name in existing_cols:
                    continue
                try:
                    connection.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))
                except Exception as exc:
                    logger.warning("Skipping column migration %s.%s: %s", table_name, col_name, exc)


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
