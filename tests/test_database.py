from pathlib import Path

from sqlalchemy import create_engine, inspect

from app.config.database import normalize_database_url


def test_neon_postgres_url_uses_psycopg_and_keeps_ssl_options() -> None:
    url = normalize_database_url("postgresql://user:pass@host/db?sslmode=require")

    assert url.drivername == "postgresql+psycopg"
    assert url.query["sslmode"] == "require"


def test_sqlite_url_is_unchanged() -> None:
    url = normalize_database_url("sqlite:///./denivapx.db")

    assert url.drivername == "sqlite"


def test_multiple_workspace_migration_replaces_unique_owner_index() -> None:
    engine = create_engine("sqlite://")
    migration_path = Path(__file__).parents[1] / "migrations" / "20261130_allow_multiple_workspaces_per_user.sql"
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE organizations (owner_user_id VARCHAR(255))")
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX ix_organizations_owner_user_id ON organizations (owner_user_id)"
            )
            for statement in migration_path.read_text().split(";"):
                if statement.strip():
                    connection.exec_driver_sql(statement)
            indexes = inspect(connection).get_indexes("organizations")
            owner_index = next(index for index in indexes if index["name"] == "ix_organizations_owner_user_id")
            assert not owner_index["unique"]
            connection.exec_driver_sql(
                "INSERT INTO organizations (owner_user_id) VALUES ('same-user'), ('same-user')"
            )
    finally:
        engine.dispose()
