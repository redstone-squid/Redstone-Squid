"""Publish and maintain records for expandable doors through the ordinary records worker."""

from functools import partial

import anyio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor, WorkerActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion import ExpansionFormulas, ExpansionParameter, ExpansionVariant
from squid.core.builds.models import Door
from squid.core.records.application import RecordComputationService
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.queries import DoorPointQuery, DoorRecordQueryService
from squid.core.records.application.read_models import RecordGrouping, RecordListFilters
from squid.core.tags.models import (
    TagAuthority,
    TagDefinition,
    TagModerationStatus,
    TagRelation,
    TagSemanticKind,
    TagValueType,
)
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


async def test_worker_tracks_a_family_before_and_after_a_fixed_door_enters(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    worker = partial(RecordComputationService, uow_factory=factory, compute_limiter=anyio.CapacityLimiter(1))
    context = ActingContext.worker("test-worker")
    query = DoorRecordQuery()
    queries = DoorRecordQueryService(uow_factory=factory, lookups=anyio.CapacityLimiter(2))
    visitor = ActingContext.direct(AnonymousActor())
    async with build_edit_session(sessions) as session:
        submitter = Account()
        session.add(submitter)
        await session.flush()
        submitter_id = submitter.id
        family = Door(
            submitter_account_id=submitter_id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            scaling=ExpandableDoor(
                ExpansionFormulas(
                    parameters=(
                        ExpansionParameter(
                            name="n",
                            minimum=3,
                            maximum=20,
                            maximum_kind="finite",
                            initial_steps=(),
                            repeating_steps=(1,),
                        ),
                    ),
                    branches=(
                        ExpansionVariant(opening_width="n", opening_height="n", opening_depth="2", volume="10n"),
                    ),
                )
            ),
        )
        session.add(family)
        await session.flush()
        family_id = family.id

    await worker(actor=context.effective).process_queue()
    async with factory() as uow:
        publication = await uow.record_regions.current(query)
        assert publication is not None
        assert publication.published is not None
        assert publication.published.result is not None
        first = publication.published.result
        region = first.at((8, 8, 2))
        assert region is not None
        assert region.holder_ids == (family_id,)
        assert first.at((8, 9, 2)) is None
        assert first.at((8, 8, 1)) is None
        assert not [listed.record for listed in (await uow.record_queries.list_published_records(page_size=1)).items]

    unseen = await queries.lookup(DoorPointQuery(opening=(8, 8, 2)))
    assert unseen.evaluation.ranking == region.ranking

    async with build_edit_session(sessions) as session:
        fixed = Door(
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

    await worker(actor=context.effective).process_queue()
    async with factory() as uow:
        at_eight = await uow.record_regions.history(query, (8, 8, 2))
        at_nine = await uow.record_regions.history(query, (9, 9, 2))
        assert [entry.holder_ids for entry in at_eight] == [(family_id,), (fixed_id,)]
        assert [entry.holder_ids for entry in at_nine] == [(family_id,)]

    challenger = await queries.lookup(DoorPointQuery(opening=(8, 8, 2)))
    assert challenger.evaluation.ranking.holder_ids == at_eight[-1].holder_ids
    async with build_edit_session(sessions) as session:
        family = await session.get_one(Door, family_id)
        family.submission_status = BuildStatus.REJECTED
    await worker(actor=context.effective).process_queue()
    async with factory() as uow:
        at_eight = await uow.record_regions.history(query, (8, 8, 2))
        at_nine = await uow.record_regions.history(query, (9, 9, 2))
        assert [entry.holder_ids for entry in at_eight] == [(family_id,), (fixed_id,)]
        assert [entry.holder_ids for entry in at_nine] == [(family_id,), ()]

    async with build_edit_session(sessions) as session:
        fixed = await session.get_one(Door, fixed_id)
        fixed.submission_status = BuildStatus.REJECTED
    await worker(actor=context.effective).process_queue()
    async with build_edit_session(sessions) as session:
        fixed = await session.get_one(Door, fixed_id)
        fixed.submission_status = BuildStatus.APPROVED
    await worker(actor=context.effective).process_queue()
    async with factory() as uow:
        revived = await uow.record_regions.history(query, (8, 8, 2))
        assert [entry.holder_ids for entry in revived] == [(family_id,), (fixed_id,), (), (fixed_id,)]
        assert revived[-2].retired


async def test_expandable_catalogue_lists_open_and_inherited_categories(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    async with build_edit_session(sessions) as session:
        submitter = Account()
        session.add(submitter)
        tags = [
            TagDefinition(
                stable_key=key,
                display_name=label,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.RESTRICTION,
                restriction_type="wiring-placement",
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )
            for key, label in (("expandable", "Expandable"), ("infinitely_expandable", "Infinitely Expandable"))
        ]
        session.add_all(tags)
        await session.flush()
        generic, infinite = (tag.id for tag in tags)
        session.add(TagRelation(source_tag_id=infinite, relation_kind="is_a", target_tag_id=generic))
        submitter_id = submitter.id
        fixed = Door(
            submitter_account_id=submitter_id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=4,
            door_height=4,
            width=8,
            height=8,
            depth=2,
        )
        family = Door(
            submitter_account_id=submitter_id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            scaling=ExpandableDoor(
                ExpansionFormulas(
                    parameters=(
                        ExpansionParameter(
                            name="n",
                            minimum=1,
                            maximum_kind="unbounded",
                            initial_steps=(),
                            repeating_steps=(1,),
                        ),
                    ),
                    branches=(ExpansionVariant(opening_width="n", opening_height="4", volume="10n"),),
                )
            ),
        )
        session.add_all([fixed, family])
        await session.flush()
        family_id = family.id

    await RecordComputationService(
        uow_factory=factory, actor=WorkerActor(worker_name="test-worker"), compute_limiter=anyio.CapacityLimiter(1)
    ).process_queue()
    async with factory() as uow:
        listing = await uow.record_queries.list_published_records(page_size=20, group_by=RecordGrouping.CATEGORY)
        assert len({listed.record.category_id for listed in listing.items}) == 3
        filters = RecordListFilters(tag_ids=(generic,))
        expandable = await uow.record_queries.list_published_records(filters=filters, page_size=20)
        titles = {listed.record.name.inline for listed in expandable.items}
        assert "Smallest 4x4 Door (Expandable)" in titles
        assert "Smallest 4x4 Door (Infinitely Expandable)" in titles
        assert "Smallest 4x4 Door" not in titles
        choices = await uow.record_queries.record_category_choices(filters=filters)
        assert {"Expandable", "Infinitely Expandable"} <= {tag.name for tag in choices.restrictions}

        infinite_region = await uow.record_regions.current(DoorRecordQuery(restriction_ids=frozenset({infinite})))
        assert infinite_region is not None
        assert infinite_region.published is not None
        assert infinite_region.published.result is not None
        winner = infinite_region.published.result.at((100, 4, 1))
        assert winner is not None
        assert winner.holder_ids == (family_id,)
