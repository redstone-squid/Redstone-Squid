"""The role-assignment backfill preserves authorization for the legacy administrator and trusted tiers."""

from collections.abc import AsyncGenerator, Iterator
from functools import partial

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from testcontainers.postgres import PostgresContainer

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import Actor, UserActor
from squid.core.permissions.application import PermissionService
from tests.integration.databases import temporary_database
from tests.support.database import TEST_WORKER

pytestmark = pytest.mark.asyncio(loop_scope="module")

TABLES_REVISION = "d8e9f0a1b2c3"

GUILD = 900
TRUSTED_ROLE = 901
OTHER_ROLE = 902


@pytest.fixture(scope="module")
def backfill_database_url(postgres_container: PostgresContainer) -> Iterator[str]:
    with temporary_database(postgres_container) as url:
        yield url


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def backfilled(backfill_database_url: str) -> AsyncGenerator[tuple[async_sessionmaker, dict[str, int]]]:
    """Migrate the legacy authorization tiers once for the read-only policy checks."""
    config = Config(toml_file="pyproject.toml")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SQUID_DATABASE_URL", backfill_database_url)
        command.upgrade(config, TABLES_REVISION)

    engine = create_engine(backfill_database_url)
    with engine.begin() as connection:
        administrator = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
        ordinary = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
        trusted_member = connection.execute(text("INSERT INTO accounts DEFAULT VALUES RETURNING id")).scalar_one()
        connection.execute(
            text(
                "INSERT INTO global_administrators (account_id, granted_by_account_id, granted_at) "
                "VALUES (:account_id, :granted_by, '2026-01-01T00:00:00Z')"
            ),
            {"account_id": administrator, "granted_by": ordinary},
        )
        connection.execute(
            text("INSERT INTO server_settings (server_id, trusted_roles_ids) VALUES (:guild, ARRAY[:role]::bigint[])"),
            {"guild": GUILD, "role": TRUSTED_ROLE},
        )
        connection.execute(
            text(
                "INSERT INTO api_keys (key_id, secret_hash, label, scopes, owner_account_id) "
                "VALUES ('legacy', '\\x00'::bytea, 'legacy', ARRAY['builds:read','votes:cast'], :owner)"
            ),
            {"owner": administrator},
        )
    engine.dispose()

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SQUID_DATABASE_URL", backfill_database_url)
        command.upgrade(config, "head")

    async_engine = create_async_engine(backfill_database_url.replace("psycopg2", "asyncpg"))
    accounts = {"administrator": administrator, "ordinary": ordinary, "trusted_member": trusted_member}
    try:
        yield async_sessionmaker(async_engine, expire_on_commit=False), accounts
    finally:
        await async_engine.dispose()


def _subject(accounts: dict[str, int], who: str) -> Actor:
    """The subject each legacy tier used to describe."""
    if who == "trusted_member":
        return UserActor(
            account_id=accounts[who],
            discord_role_ids=frozenset({TRUSTED_ROLE}),
            guild_id=GUILD,
        )
    return UserActor(account_id=accounts[who], discord_role_ids=frozenset({OTHER_ROLE}), guild_id=GUILD)


@pytest.mark.parametrize(
    ("who", "node", "expected"),
    [
        # The old `check_is_global_admin` tier.
        ("administrator", "build.submission.approve", True),
        ("administrator", "build.submission.reject", True),
        ("administrator", "tag.proposal.approve", True),
        ("administrator", "account.claim.list", True),
        ("administrator", "version.entry.create", True),
        ("administrator", "restriction.alias.create", True),
        # ...which stopped short of the destructive and permission-granting surface.
        ("administrator", "record.entry.rebuild", False),
        ("administrator", "bot.tree.sync", False),
        ("administrator", "perm.grant.global", False),
        # The old `check_is_trusted_or_global_admin` tier.
        ("trusted_member", "build.schematic.measure_timing", True),
        ("trusted_member", "vote.log_delete.cast", True),
        ("trusted_member", "vote.weight.staff", True),
        ("trusted_member", "build.submission.approve", False),
        ("trusted_member", "settings.server.edit", False),
        ("trusted_member", "record.entry.inspect", False),
        # Everyone else.
        ("ordinary", "build.schematic.measure_timing", False),
        ("ordinary", "vote.log_delete.cast", False),
        ("ordinary", "settings.server.edit", False),
        # Public reads stay public for all three.
        ("ordinary", "build.submission.read", True),
        ("trusted_member", "build.submission.read", True),
    ],
)
async def test_the_new_resolver_matches_the_old_tiers(
    backfilled: tuple[async_sessionmaker, dict[str, int]],
    who: str,
    node: str,
    expected: bool,
) -> None:
    session_factory, accounts = backfilled
    permissions = PermissionService(uow_factory=partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER))

    assert (await permissions.check(_subject(accounts, who), node)).allowed is expected


async def test_the_original_grant_origin_survives(
    backfilled: tuple[async_sessionmaker, dict[str, int]],
) -> None:
    """Carry the original granting account and timestamp into the new role assignment."""
    session_factory, accounts = backfilled

    async with session_factory() as session:
        row = (
            await session.execute(
                text(
                    "SELECT granted_by_account_id, granted_at, reason FROM permission_role_assignments "
                    "WHERE subject_account_id = :account_id"
                ),
                {"account_id": accounts["administrator"]},
            )
        ).one()

    assert row.granted_by_account_id == accounts["ordinary"]
    assert row.granted_at.year == 2026
    assert row.reason == "Backfilled from global_administrators"


async def test_api_key_scopes_become_node_patterns(
    backfilled: tuple[async_sessionmaker, dict[str, int]],
) -> None:
    session_factory, _accounts = backfilled

    async with session_factory() as session:
        scopes = (await session.execute(text("SELECT scopes FROM api_keys WHERE key_id = 'legacy'"))).scalar_one()

    assert sorted(scopes) == ["build.submission.read", "vote.poll.cast"]
