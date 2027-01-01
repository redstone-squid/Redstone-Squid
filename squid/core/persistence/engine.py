"""Process-level SQLAlchemy engine and session infrastructure."""

from functools import cache
from pathlib import Path
from time import monotonic
from typing import override

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import make_url, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool, PoolProxiedConnection

from squid import PROJECT_ROOT
from squid.config import DatabaseConfig
from squid.core.errors import DataIntegrityError
from squid.core.observability import active_telemetry, record_histogram, trace_span
from squid.core.persistence.migration_history import HISTORY_TABLE

# Only the latest event for a revision can authorize rollback. A stamp, downgrade
# or merge ends the chain because it cannot attest to a single compatible parent.
_COMPATIBLE_ANCESTOR = text(f"""
    WITH RECURSIVE latest AS (
        SELECT DISTINCT ON (revision) revision, down_revisions, direction, compatible_with_parent
        FROM {HISTORY_TABLE}
        ORDER BY revision, id DESC
    ), compatible(revision) AS (
        SELECT version_num::text FROM alembic_version WHERE (SELECT count(*) FROM alembic_version) = 1
        UNION
        SELECT step.down_revisions[1]::text
        FROM compatible JOIN latest AS step USING (revision)
        WHERE step.direction = 'upgrade' AND step.compatible_with_parent
          AND cardinality(step.down_revisions) = 1
    )
    SELECT EXISTS (SELECT FROM compatible WHERE revision = :expected)
""")


class InstrumentedPool(AsyncAdaptedQueuePool):
    """Include queueing and opening new connections in acquisition time."""

    @override
    def connect(self) -> PoolProxiedConnection:
        with trace_span("db.connection.acquire"):
            started = monotonic()
            try:
                return super().connect()
            finally:
                record_histogram("squid.db.connection_acquire_seconds", monotonic() - started)


class DatabaseEngine:
    """Own the async PostgreSQL connection pool and session factory for one process."""

    def __init__(
        self,
        config: DatabaseConfig,
        *,
        application_name: str = "squid",
        jit: bool = True,
        debug: bool = False,
    ) -> None:
        """Create an asyncpg connection pool for the configured database.

        Args:
            config: Database connection settings.
            application_name: How the connections appear in `pg_stat_activity`.
            jit: Whether PostgreSQL may compile expensive queries. Compiling repeats on every run,
                so it slows short ones whose cost is overestimated.
            debug: Whether to log SQL statements.
        """
        base = make_url(config.url.get_secret_value())
        self.async_engine: AsyncEngine = create_async_engine(
            base.set(drivername="postgresql+asyncpg"),
            echo=debug,
            poolclass=InstrumentedPool if active_telemetry() else AsyncAdaptedQueuePool,
            pool_size=config.pool_size,
            max_overflow=config.pool_max_overflow,
            pool_timeout=config.pool_timeout_seconds,
            connect_args={"server_settings": {"application_name": application_name} | ({} if jit else {"jit": "off"})},
        )
        self.async_session: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.async_engine, expire_on_commit=False
        )
        if (telemetry := active_telemetry()) is not None:
            telemetry.instrument_database(self.async_engine.sync_engine)

    async def close(self) -> None:
        """Release the database connection pool."""
        await self.async_engine.dispose()

    async def ping(self) -> None:
        """Execute a lightweight query to verify the async connection path."""
        async with self.async_session() as session:
            await session.execute(select(1))

    async def check_readiness(self) -> None:
        """Accept the exact schema or a chain of explicitly compatible upgrades."""
        expected = expected_migration_heads()
        async with self.async_session() as session:
            versions = frozenset((await session.scalars(text("SELECT version_num FROM alembic_version"))).all())
            if versions == expected:
                return
            if len(versions) == len(expected) == 1 and await session.scalar(
                _COMPATIBLE_ANCESTOR, {"expected": next(iter(expected))}
            ):
                return
        msg = "The database migration revision does not match this application release."
        raise DataIntegrityError(
            msg,
            context={"database_heads": sorted(versions), "application_heads": sorted(expected)},
            developer_action="Run the release migration job before making the service ready.",
        )


def migration_heads(root: Path = PROJECT_ROOT) -> frozenset[str]:
    """Return the migration heads in the source tree at `root`."""
    config = Config(toml_file=root / "pyproject.toml")
    return frozenset(ScriptDirectory.from_config(config).get_heads())


@cache
def expected_migration_heads() -> frozenset[str]:
    """Read the migration heads shipped in this source/image exactly once."""
    return migration_heads()
