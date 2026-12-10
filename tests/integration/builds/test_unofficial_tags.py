"""Finding unofficial tag names and the builds holding them, in PostgreSQL."""

from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.application.unofficial_tags import UnofficialName
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import Info
from squid.core.builds.models import OtherBuild
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER


async def test_names_are_grouped_by_kind_and_normalized_spelling(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with build_edit_session(migrated_session_factory) as session:
        submitter = Account()
        session.add(submitter)
        await session.flush()
        submitter_id = submitter.id
    infos: list[Info] = [
        {"unknown_restrictions": {"wiring_placement_restrictions": ["Hand-wired"]}, "unknown_patterns": ["Spiral"]},
        {"unknown_restrictions": {"miscellaneous_restrictions": ["hand-wired "]}},
        {"unknown_restrictions": {"component_restrictions": ["Hand-wired"]}},
        {"unknown_showcase_tags": ["Hand-wired"]},
    ]
    ids: list[int] = []
    for info in infos:
        build = OtherBuild(
            submission_status=BuildStatus.APPROVED, submitter_account_id=submitter_id, ai_generated=False
        )
        build.extra_info = info
        await transact(repository, lambda uow, build=build: uow.builds.save(build), commit=True)
        ids.append(build.id)

    async with repository() as uow:
        names = await uow.build_queries.unofficial_names(limit=10)
        holders = await uow.build_queries.unofficial_holders("restriction", "HAND-WIRED")

    assert names[0] == UnofficialName("restriction", "Hand-wired", 3)
    assert {(name.kind, name.builds) for name in names[1:]} == {("pattern", 1), ("showcase", 1)}
    assert holders == (ids[0], ids[1], ids[2])
