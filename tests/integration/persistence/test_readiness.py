"""Check rollback readiness against the migration ledger in PostgreSQL."""

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from squid.config import DatabaseConfig
from squid.core.errors import DataIntegrityError
from squid.core.persistence.engine import DatabaseEngine, expected_migration_heads


async def test_only_a_continuous_chain_of_compatible_upgrades_is_ready(migrated_database_url: str) -> None:
    database = DatabaseEngine(DatabaseConfig(url=SecretStr(migrated_database_url)))
    (head,) = expected_migration_heads()
    step = text("""
        INSERT INTO alembic_migration_history
            (revision, down_revisions, direction, compatible_with_parent, duration_ms, release_version, applied_from)
        VALUES (:revision, :parents, :direction, :compatible, 0, 'test', 'test')
    """)
    try:
        await database.check_readiness()
        async with database.async_session.begin() as session:
            await session.execute(text("UPDATE alembic_version SET version_num = 'future'"))
        with pytest.raises(DataIntegrityError):
            await database.check_readiness()

        async with database.async_session.begin() as session:
            await session.execute(
                step,
                [
                    dict(revision="next", parents=[head], direction="upgrade", compatible=True),
                    dict(revision="future", parents=["next"], direction="upgrade", compatible=True),
                ],
            )
        await database.check_readiness()

        for parents, direction, compatible in (
            ([head], "upgrade", False),
            ([head], "stamp", True),
            ([head], "downgrade", True),
            ([head, "branch"], "upgrade", True),
        ):
            async with database.async_session.begin() as session:
                await session.execute(
                    step, dict(revision="next", parents=parents, direction=direction, compatible=compatible)
                )
            with pytest.raises(DataIntegrityError):
                await database.check_readiness()
    finally:
        await database.close()
