"""Infrastructure fixtures for integration tests."""

import sys
from collections.abc import AsyncGenerator, AsyncIterator, Generator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from testcontainers.core.config import testcontainers_config
from testcontainers.postgres import PostgresContainer

from tests.integration.databases import temporary_database


@pytest.fixture(scope="session")
def postgres_container() -> Generator[PostgresContainer]:
    """Run one PostgreSQL container for the integration-test session."""
    previous_ryuk_setting = testcontainers_config.ryuk_disabled
    if sys.platform == "win32":
        testcontainers_config.ryuk_disabled = True
    try:
        # These databases are discarded with the container. Flushing every clone to disk
        # adds substantial setup time and only matters for recovery after a server crash.
        postgres = PostgresContainer(
            "pgvector/pgvector:pg18@sha256:38681dc6eaf55308e2a4c6de392d131652dcfac70e1263e35cd9b5ea3fe39782",
            driver="psycopg2",
        )
        with postgres.with_command("postgres -c fsync=off") as container:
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
def migrated_template(postgres_container: PostgresContainer) -> Generator[str]:
    with temporary_database(postgres_container) as url:
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("SQUID_DATABASE_URL", url)
            command.upgrade(Config(toml_file="pyproject.toml"), "head")
        yield url


@pytest.fixture
def migrated_database_url(
    postgres_container: PostgresContainer, migrated_template: str, monkeypatch: pytest.MonkeyPatch
) -> Generator[str]:
    """Give each test its own database at Alembic head."""
    with temporary_database(postgres_container, template=migrated_template) as url:
        monkeypatch.setenv("SQUID_DATABASE_URL", url)
        yield url


@pytest.fixture
async def migrated_session_factory(migrated_database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_database_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://"))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
