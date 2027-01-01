"""Publish computed records through the real schema and transaction boundary."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.builds.domain.models import BuildKind
from squid.core.events.models import DomainEvent
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.computation.results import (
    CategoryCandidates,
    ComputedRecordResult,
)
from squid.core.records.domain import Candidate, Ranking, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.frontier import HolderPeriod
from squid.core.records.timeline_models import Record
from tests.support.build_edits import transact_build_edit as transact
from tests.support.catalogue import formatted_title
from tests.support.database import TEST_WORKER
from tests.support.record_batches import batch_with_records
from tests.support.submission_targets import seed_account_and_version, submission_build


def _batch(rules_revision_id: int, build_ids: list[int]) -> ComputationBatch:
    started_at = datetime(2020, 1, 1, tzinfo=UTC)
    candidates = tuple(
        Candidate(
            build_id=build_id,
            completion_at=started_at + timedelta(days=index),
            fixed_volume=20 - index,
        )
        for index, build_id in enumerate(build_ids)
    )
    record_title = CategoryCandidates(
        identity=CategoryIdentity(DoorShape("2x3", "Door", (20,)), ()),
        tags=(),
        category_text=formatted_title("2x3 Door"),
        builds=tuple(CandidateBuild(BuildKind.DOOR, candidate, frozenset(), (), ()) for candidate in candidates),
        dimensions=(2, 3),
    )
    computed = ComputedRecordResult(
        criterion=RecordCriterion.SMALLEST,
        version_id=None,
        category=record_title,
        title=formatted_title("Smallest 2x3 Door"),
        ranking=Ranking(holder_ids=(build_ids[-1],)),
        history=tuple(
            HolderPeriod(
                build_ids=(candidate.build_id,),
                held_from=candidate.completion_at,
                held_until=candidates[index + 1].completion_at if index + 1 < len(candidates) else None,
            )
            for index, candidate in enumerate(candidates)
            if candidate.completion_at is not None
        ),
    )
    empty = ComputationBatch(rules_revision_id, BuildKind.DOOR, 1, frozenset(), ())
    return batch_with_records(empty, (computed,))


def _changes(events: list[DomainEvent]) -> list[list[tuple[str, list[int], list[int]]]]:
    return [
        [(change["change"], change["previous_holder_ids"], change["holder_ids"]) for change in event.payload["changes"]]  # type: ignore[index,union-attr]
        for event in events
    ]


async def _events(sessions: async_sessionmaker[AsyncSession]) -> list[DomainEvent]:
    async with sessions() as session:
        return list(
            (
                await session.execute(
                    select(DomainEvent).where(DomainEvent.event_type == "record_run.published").order_by(DomainEvent.id)
                )
            )
            .scalars()
            .all()
        )


async def _doors(sessions: async_sessionmaker[AsyncSession], count: int) -> list[int]:
    owner = await seed_account_and_version(sessions)
    builds = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    build_ids: list[int] = []
    for _ in range(count):
        build = submission_build(BuildKind.DOOR, owner)
        await transact(builds, lambda uow, build=build: uow.builds.save(build), commit=True)
        assert build.id is not None
        build_ids.append(build.id)
    return build_ids


async def test_publication_renames_quietly_and_reports_holder_changes(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 5)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(BuildKind.DOOR), commit=True),
        build_ids,
    )

    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    record_id = await _record_id(sessions)
    # A renamed title keeps its result and announces nothing.
    batch = batch_with_records(batch, (replace(batch.records[0], title=formatted_title("Updated smallest door")),))
    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    # Handing the record to another build is a holder change.
    moved = replace(batch.records[0], ranking=Ranking(holder_ids=(build_ids[0],)))
    await transact(
        records, lambda uow: uow.record_publication.publish(batch_with_records(batch, (moved,))), commit=True
    )

    events = await _events(sessions)
    assert [event.payload["baseline"] for event in events] == [True, False]
    assert _changes(events) == [
        [("appeared", [], [build_ids[-1]])],
        [("holders_changed", [build_ids[-1]], [build_ids[0]])],
    ]
    async with records() as uow:
        latest = await uow.record_queries.get_in_scope(record_id, "all_time")
    assert latest is not None
    assert latest.name.formal.first_line == "Updated smallest door"
    assert latest.holder_build_ids == (build_ids[0],)
    assert latest.changed_at is not None
    assert latest.changed_at.utcoffset() == timedelta(0)


async def test_retirement_and_revival_keep_the_title(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 2)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(BuildKind.DOOR), commit=True),
        build_ids,
    )
    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    record_id = await _record_id(sessions)

    retired = await transact(
        records,
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=2), ())),
        commit=True,
    )
    assert retired.retired == 1
    async with records() as uow:
        assert (await uow.record_queries.list_published_records(page_size=1)).total == 0
        shown = await uow.record_queries.get_in_scope(record_id, "all_time")
        live = await uow.record_publication.live_categories(BuildKind.DOOR)
        groups = await uow.record_publication.live_groups(BuildKind.DOOR)
    assert shown is not None
    assert shown.retired_at is not None
    assert shown.holder_build_ids == ()
    assert not live
    assert not groups

    await transact(records, lambda uow: uow.record_publication.publish(replace(batch, input_generation=3)), commit=True)
    async with records() as uow:
        assert (await uow.record_queries.record_category_choices()).openings == ("nx(n+1)", "tall")
        revived = await uow.record_queries.get_in_scope(record_id, "all_time")
        groups = await uow.record_publication.live_groups(BuildKind.DOOR)
        live = await uow.record_publication.live_categories(BuildKind.DOOR, groups)
        memberships = await uow.record_publication.memberships(BuildKind.DOOR, frozenset(build_ids))
    assert revived is not None
    assert revived.retired_at is None
    assert revived.holder_build_ids == (build_ids[-1],)
    assert live == batch.affected_categories
    assert memberships == {build_id: batch.affected_categories for build_id in build_ids}
    assert [change[0][0] for change in _changes(await _events(sessions))] == ["appeared", "retired", "revived"]


async def test_an_older_generation_cannot_replace_a_newer_publication(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 2)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(BuildKind.DOOR), commit=True),
        build_ids,
    )
    await transact(records, lambda uow: uow.record_publication.publish(replace(batch, input_generation=5)), commit=True)

    stale = replace(batch.records[0], ranking=Ranking(holder_ids=(build_ids[0],)))
    await transact(
        records,
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=4), (stale,))),
        commit=True,
    )
    await transact(
        records,
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=4), ())),
        commit=True,
    )

    async with records() as uow:
        (published,) = [
            listed.record for listed in (await uow.record_queries.list_published_records(page_size=10)).items
        ]
    assert published.holder_build_ids == (build_ids[-1],)


async def _record_id(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session:
        return (await session.scalars(select(Record.id))).one()
