"""Publish and maintain family-only competitions through the ordinary records worker."""

from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.models import Account
from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.expansion import DoorExpansion, ExpansionBranch, ExpansionParameter
from squid.core.builds.models import DoorBuild
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application.competition_publications import DoorCompetition
from squid.core.records.application.services import RecordComputationService
from tests.support.build_edits import build_edit_session


async def test_worker_tracks_a_family_before_and_after_a_fixed_door_enters(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    worker = RecordComputationService(uow_factory=factory)
    context = ActingContext.worker("test-worker")
    competition = DoorCompetition()
    async with build_edit_session(sessions) as session:
        submitter = Account()
        session.add(submitter)
        await session.flush()
        submitter_id = submitter.id
        family = DoorBuild(
            submitter_account_id=submitter_id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            expansion=DoorExpansion(
                parameters=(
                    ExpansionParameter(
                        name="n", minimum=3, maximum=20, maximum_kind="finite", initial_steps=(), repeating_steps=(1,)
                    ),
                ),
                branches=(ExpansionBranch(opening_width="n", opening_height="n", opening_depth="2", volume="10n"),),
            ),
        )
        session.add(family)
        await session.flush()
        family_id = family.id

    await worker.process_queue(context=context)
    async with factory() as uow:
        publication = await uow.record_competitions.current(competition)
        assert publication is not None
        assert publication.published is not None
        assert publication.published.result is not None
        first = publication.published.result
        region = first.at((8, 8, 2))
        assert region is not None
        assert region.holder_ids == (family_id,)
        assert first.at((8, 9, 2)) is None
        assert first.at((8, 8, 1)) is None
        assert not (await uow.records.list_published_records(page_size=1)).items

    async with build_edit_session(sessions) as session:
        fixed = DoorBuild(
            submitter_account_id=submitter_id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=8,
            door_height=8,
            door_depth=2,
            width=3,
            height=3,
            depth=3,
        )
        session.add(fixed)
        await session.flush()
        fixed_id = fixed.id

    await worker.process_queue(context=context)
    async with factory() as uow:
        at_eight = await uow.record_competitions.history(competition, (8, 8, 2))
        at_nine = await uow.record_competitions.history(competition, (9, 9, 2))
        assert [entry.holder_ids for entry in at_eight] == [(family_id,), (fixed_id,)]
        assert [entry.holder_ids for entry in at_nine] == [(family_id,)]

    async with build_edit_session(sessions) as session:
        family = await session.get_one(DoorBuild, family_id)
        family.submission_status = BuildStatus.REJECTED
    await worker.process_queue(context=context)
    async with factory() as uow:
        at_eight = await uow.record_competitions.history(competition, (8, 8, 2))
        at_nine = await uow.record_competitions.history(competition, (9, 9, 2))
        assert [entry.holder_ids for entry in at_eight] == [(family_id,), (fixed_id,)]
        assert [entry.holder_ids for entry in at_nine] == [(family_id,), ()]
