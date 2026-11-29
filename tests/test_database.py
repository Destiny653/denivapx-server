from app.config.database import normalize_database_url


def test_neon_postgres_url_uses_psycopg_and_keeps_ssl_options() -> None:
    url = normalize_database_url("postgresql://user:pass@host/db?sslmode=require")

    assert url.drivername == "postgresql+psycopg"
    assert url.query["sslmode"] == "require"


def test_sqlite_url_is_unchanged() -> None:
    url = normalize_database_url("sqlite:///./denivapx.db")

    assert url.drivername == "sqlite"
