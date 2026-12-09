"""Infrastructure fixtures for integration tests."""

import sys
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Generator
from contextlib import closing

import psycopg2
import pytest
from alembic import command
from alembic.config import Config
from psycopg2 import sql
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from testcontainers.core.config import testcontainers_config
from testcontainers.postgres import PostgresContainer


@pytest.fixture(scope="session")
def postgres_container() -> Generator[PostgresContainer]:
    """Run one PostgreSQL container for the integration-test session."""
    previous_ryuk_setting = testcontainers_config.ryuk_disabled
    if sys.platform == "win32":
        testcontainers_config.ryuk_disabled = True
    try:
        with PostgresContainer("pgvector/pgvector:0.8.1-pg17", driver="psycopg2") as container:
            yield container
    finally:
        testcontainers_config.ryuk_disabled = previous_ryuk_setting


@pytest.fixture
async def async_engine(postgres_container: PostgresContainer) -> AsyncGenerator[AsyncEngine]:
    """Create an async engine on the current pytest event loop."""
    url = postgres_container.get_connection_url(driver="asyncpg")
    engine = create_async_engine(url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def async_session_factory(async_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Keep loaded values available after commit so tests can inspect them outside the transaction."""
    return async_sessionmaker(async_engine, expire_on_commit=False)


@pytest.fixture(scope="session")
def migrated_database_admin_url(postgres_container: PostgresContainer) -> str:
    """Migrate an unused database once so every repository test can clone it."""
    admin_url = postgres_container.get_connection_url(driver="psycopg2")
    with closing(psycopg2.connect(admin_url.replace("postgresql+psycopg2://", "postgresql://"))) as connection:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("CREATE DATABASE squid_test_template")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SQUID_DATABASE_URL", admin_url.rsplit("/", 1)[0] + "/squid_test_template")
        command.upgrade(Config(toml_file="pyproject.toml"), "head")
    return admin_url


@pytest.fixture
def migrated_database_url(
    migrated_database_admin_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[str]:
    """Give each test its own database at Alembic head."""
    database_name = f"redstone_squid_{uuid.uuid4().hex}"
    database = sql.Identifier(database_name)
    database_url = migrated_database_admin_url.rsplit("/", 1)[0] + f"/{database_name}"
    monkeypatch.setenv("SQUID_DATABASE_URL", database_url)
    with closing(
        psycopg2.connect(migrated_database_admin_url.replace("postgresql+psycopg2://", "postgresql://"))
    ) as connection:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE squid_test_template").format(database))
        try:
            yield database_url
        finally:
            with connection.cursor() as cursor:
                cursor.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(database))


@pytest.fixture
async def migrated_session_factory(migrated_database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_database_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://"))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
