"""Publish computed records through the real schema and transaction boundary."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from itertools import pairwise

import anyio
import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.builds.domain import BuildCategory
from squid.core.events.models import DomainEvent
from squid.core.records.application.candidates import CandidateTag
from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.computation.results import (
    CategoryCandidates,
    ComputedRecordResult,
    HolderHistoryEntry,
)
from squid.core.records.application.computation.snapshots import PriorPublication
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    RecordCriterion,
    RecordResolution,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import RecomputeTarget, RecordTagRole
from squid.core.records.models import (
    MaterializationSource,
    RecordDefinition,
    RecordDefinitionTag,
    RecordRecomputeQueueItem,
    RulesRevision,
)
from squid.core.records.timeline_models import TimelineCurrent, TimelinePublication, TimelineTitle
from squid.core.tags.domain.models import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.catalogue import formatted_title
from tests.support.database import TEST_WORKER, record_queries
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
        candidates=candidates,
        dimensions=(2, 3),
    )
    computed = ComputedRecordResult(
        criterion=RecordCriterion.SMALLEST,
        version_id=None,
        category=record_title,
        title=formatted_title("Smallest 2x3 Door"),
        resolution=RecordResolution(holder_ids=(build_ids[-1],)),
        history=tuple(
            HolderHistoryEntry(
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
        build = submission_build(BuildCategory.DOOR, owner)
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
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True), build_ids
    )

    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    title_id = await _title_id(sessions)
    # A renamed title keeps its standing and announces nothing.
    batch = batch_with_records(batch, (replace(batch.records[0], title=formatted_title("Updated smallest door")),))
    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    # Handing the record to another build is a holder change.
    moved = replace(batch.records[0], resolution=RecordResolution(holder_ids=(build_ids[0],)))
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
        latest = await uow.record_queries.get_title_standing(title_id, "all_time")
    assert latest is not None
    assert latest.name.formal.first_line == "Updated smallest door"
    assert latest.holder_build_ids == (build_ids[0],)
    assert latest.changed_at is not None
    assert latest.changed_at.utcoffset() == timedelta(0)


async def test_full_publication_exceeds_asyncpg_argument_limit(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    build_ids = await _doors(sessions, 1)
    revision = await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True)
    batch = replace(_batch(revision, build_ids), full=True)
    computed = batch.records[0]
    # Give the synthetic titles a newer generation so the publisher skips them
    # all without writing tens of thousands of unrelated standings.
    async with sessions.begin() as session:
        assert computed.category.identity == CategoryIdentity(DoorShape("2x3", "Door", (20,)))
        await session.execute(
            text("""
                WITH categories AS (
                    INSERT INTO record_categories (
                        build_kind, edition, door_size, door_width, door_height, door_depth, orientation,
                        type_ids, type_names, restriction_ids, restriction_values
                    )
                    SELECT 'door', 'Java', width || 'x3', width, 3, 1, 'Door', '{20}', '{}', '{}', '[]'
                    FROM generate_series(3, 32770) AS width
                    RETURNING id
                )
                INSERT INTO record_timeline_titles
                    (base_title, build_kind, edition, category_id, fingerprint, input_generation)
                SELECT 'smallest', 'door', 'Java', id, '', 2 FROM categories
            """)
        )

    batch = batch_with_records(
        batch,
        (
            computed,
            *(
                replace(
                    computed,
                    category=replace(
                        computed.category, identity=CategoryIdentity(DoorShape(f"{width}x3", "Door", (20,)))
                    ),
                )
                for width in range(3, 32771)
            ),
        ),
    )
    async with records() as uow:
        await uow.record_queue.request_full((BuildKind.DOOR,), target=RecomputeTarget.KIND)
        await uow.commit()
    async with records() as uow:
        lease = await uow.record_queue.claim(limit=100)
        assert lease.full
        assert lease.kind is BuildKind.DOOR
        await uow.commit()
    async with records() as uow:
        summary = await uow.record_publication.publish(batch)
        await uow.record_queue.complete(lease)
        await uow.commit()

    assert summary.records == 32769
    assert summary.changed == 1
    async with sessions() as session:
        assert await session.scalar(select(TimelineCurrent.id)) is not None
        assert (
            await session.scalar(
                select(RecordRecomputeQueueItem.id).where(RecordRecomputeQueueItem.build_kind == BuildKind.DOOR)
            )
            is None
        )


async def test_retirement_and_revival_keep_the_title(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 2)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True), build_ids
    )
    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    title_id = await _title_id(sessions)

    retired = await transact(
        records,
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=2), ())),
        commit=True,
    )
    assert retired.retired == 1
    async with records() as uow:
        assert (await uow.record_queries.list_record_categories(page_size=10)).total == 0
        assert await uow.record_queries.count_published_records() == 0
        shown = await uow.record_queries.get_title_standing(title_id, "all_time")
        prior = await uow.record_publication.prior_publication(BuildKind.DOOR, frozenset(build_ids))
    assert shown is not None
    assert shown.retired_at is not None
    assert shown.holder_build_ids == ()
    assert prior == PriorPublication()

    await transact(records, lambda uow: uow.record_publication.publish(replace(batch, input_generation=3)), commit=True)
    async with records() as uow:
        assert (await uow.record_queries.record_category_choices()).openings == (
            "2x3",
            "nx(n+1)",
            "tall",
        )
        revived = await uow.record_queries.get_title_standing(title_id, "all_time")
        prior = await uow.record_publication.prior_publication(BuildKind.DOOR, frozenset(build_ids))
    assert revived is not None
    assert revived.retired_at is None
    assert revived.holder_build_ids == (build_ids[-1],)
    assert prior.memberships == {build_id: batch.affected_categories for build_id in build_ids}
    assert [change[0][0] for change in _changes(await _events(sessions))] == ["appeared", "retired", "revived"]


async def test_archive_keeps_each_published_state_and_rejects_rewrites(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 2)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True), build_ids
    )
    first, last = build_ids
    publish = partial(transact, records, commit=True)

    await publish(lambda uow: uow.record_publication.publish(batch))
    # A new title with the same holders and measurements is not a new published state.
    renamed = replace(batch.records[0], title=formatted_title("Renamed door"))
    await publish(
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=2), (renamed,)))
    )
    # The holder improving its own build changes the published measurement.
    category = renamed.category
    improved = replace(
        renamed,
        category=replace(
            category, candidates=(category.candidates[0], replace(category.candidates[1], fixed_volume=5))
        ),
    )
    await publish(
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=3), (improved,)))
    )
    moved = replace(improved, resolution=RecordResolution(holder_ids=(first,)))
    await publish(
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=4), (moved,)))
    )
    await publish(
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=5), ()))
    )
    await publish(
        lambda uow: uow.record_publication.publish(batch_with_records(replace(batch, input_generation=6), (moved,)))
    )

    title_id = await _title_id(sessions)
    async with sessions() as session:
        published = (
            await session.scalars(
                select(TimelinePublication.published_at)
                .where(TimelinePublication.title_id == title_id)
                .order_by(TimelinePublication.id)
            )
        ).all()
    assert all(a < b for a, b in pairwise(published))
    async with records() as uow:
        before = await uow.record_queries.get_title_standing(
            title_id, "all_time", as_published_at=published[0].to_stdlib() - timedelta(1)
        )
        states = [
            await uow.record_queries.get_title_standing(title_id, "all_time", as_published_at=at.to_stdlib())
            for at in published
        ]
    assert before is None
    assert [state.holder_build_ids if state else None for state in states] == [
        (last,),
        (last,),
        (first,),
        None,
        (first,),
    ]
    # Measurements are kept as published.
    assert [state.metrics["volume"].value for state in states[:2] if state] == [19, 5]

    for statement in (update(TimelinePublication).values(run_id=None), delete(TimelinePublication)):
        async with sessions() as session:
            with pytest.raises(DBAPIError, match="append-only"):
                await session.execute(statement)


async def test_an_older_generation_cannot_replace_a_newer_publication(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 2)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True), build_ids
    )
    await transact(records, lambda uow: uow.record_publication.publish(replace(batch, input_generation=5)), commit=True)

    stale = replace(batch.records[0], resolution=RecordResolution(holder_ids=(build_ids[0],)))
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
        (published,) = (await uow.record_queries.list_published_records(page_size=10)).items
    assert published.holder_build_ids == (build_ids[-1],)


async def test_a_backstop_records_changes_no_pending_work_explains(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 2)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    batch = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True), build_ids
    )
    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)

    # Expected changes are not drift; an unexplained one is.
    moved = replace(batch.records[0], resolution=RecordResolution(holder_ids=(build_ids[0],)))
    explained = await transact(
        records,
        lambda uow: uow.record_publication.publish(
            batch_with_records(replace(batch, expected_changes=batch.affected_categories), (moved,))
        ),
        commit=True,
    )
    unexplained = await transact(
        records,
        lambda uow: uow.record_publication.publish(replace(batch, expected_changes=frozenset(), full=True)),
        commit=True,
    )

    assert (explained.drift, unexplained.drift) == (0, 1)
    async with records() as uow:
        drifts = await uow.record_diagnostics.list_drift(page_size=10)
        assert drifts.total == 1
        (drift,) = drifts.items
    assert drift.version_id is None
    assert drift.catalogue_name is not None
    assert drift.catalogue_name.inline == "Smallest 2x3 Door"
    assert drift.published["holder_build_ids"] == [build_ids[0]]
    assert drift.computed["holder_build_ids"] == [build_ids[-1]]


async def test_bulk_definitions_keep_public_requests_and_stable_title_ids(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    # Stored tags reference real restriction tags; the batch below uses ids 1 and 2.
    async with build_edit_session(sessions) as session:
        for tag_id, name in ((1, "Flush"), (2, "Seamless")):
            session.add(
                TagDefinition(
                    id=tag_id,
                    stable_key=name.casefold(),
                    display_name=name,
                    authority=TagAuthority.OFFICIAL,
                    semantic_kind=TagSemanticKind.RESTRICTION,
                    restriction_type="miscellaneous",
                    value_type=TagValueType.NONE,
                    moderation_status=TagModerationStatus.APPROVED,
                )
            )
    build = submission_build(BuildCategory.DOOR, owner)
    await transact(
        partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER),
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    assert build.id is not None
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    seed = _batch(
        await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True), [build.id]
    )
    template = seed.records[0]
    # Cross the SQLAlchemy bulk page boundary; each category expands into every base title.
    batch = replace(
        seed,
        records=tuple(
            replace(
                template,
                criterion=criterion,
                title=formatted_title(
                    criterion.value, subtitle="First completion" if criterion is RecordCriterion.FIRST else None
                ),
                category=replace(
                    template.category,
                    identity=CategoryIdentity(DoorShape(f"{size}x3", "Door", (20,)), (1,)),
                    tags=(
                        CandidateTag(id=2, kind=RecordTagRole.PATTERN, name="Spiral"),
                        CandidateTag(id=2, kind=RecordTagRole.TYPE, name="Door"),
                        CandidateTag(id=2, kind=RecordTagRole.CATEGORY, name="Utility"),
                        CandidateTag(id=1, kind=RecordTagRole.RESTRICTION, name="Flush"),
                    ),
                ),
                history=(),
            )
            for size in range(1, 221)
            for criterion in RecordCriterion
        ),
    )
    batch = batch_with_records(batch, batch.records)
    with record_queries(sessions) as first_queries:
        await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    identity = batch.records[0].category.identity
    titles = {criterion: formatted_title(f"Requested {criterion.value}") for criterion in RecordCriterion}
    await transact(
        records,
        lambda uow: uow.record_publication.save_requested_category(batch.rules_revision_id, identity, titles),
        commit=True,
    )
    assert identity in await transact(
        records, lambda uow: uow.record_publication.list_requested_categories(BuildKind.DOOR)
    )

    async with sessions() as session:
        original = {
            (row.criterion, row.title.category.identity): (row.id, row.record_id)
            for row in (
                await session.scalars(
                    select(RecordDefinition).options(
                        selectinload(RecordDefinition.title).selectinload(TimelineTitle.category)
                    )
                )
            ).all()
        }
    with record_queries(sessions) as repeated_queries:
        await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    assert identity in await transact(
        records, lambda uow: uow.record_publication.list_requested_categories(BuildKind.DOOR)
    )

    requested = CategoryIdentity(DoorShape("999x3", "Door", (20,)), (1, 2))

    async def request_category() -> None:
        await transact(
            records,
            lambda uow: uow.record_publication.save_requested_category(batch.rules_revision_id, requested, titles),
            commit=True,
        )

    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(request_category)
            tasks.start_soon(request_category)

    async with sessions() as session:
        definitions = (
            await session.scalars(
                select(RecordDefinition).options(
                    selectinload(RecordDefinition.title).selectinload(TimelineTitle.category)
                )
            )
        ).all()
        tags = (await session.scalars(select(RecordDefinitionTag))).all()
    assert len(definitions) == 221 * len(RecordCriterion)
    assert len(tags) == 222 * len(RecordCriterion)
    assert all(tag.tag_role is RecordTagRole.RESTRICTION for tag in tags)
    assert all(tag.display_order == 0 for tag in tags if tag.tag_id == 1)
    for definition in definitions:
        category = definition.title.category.identity
        if (definition.criterion, category) in original:
            assert (definition.id, definition.record_id) == original[definition.criterion, category]
        if category in {identity, requested}:
            assert definition.materialization_source is MaterializationSource.PUBLIC_LOOKUP
    for queries in (first_queries, repeated_queries):
        record_title_writes = [query for query in queries if query.startswith("INSERT INTO record_timeline_titles")]
        definition_writes = [query for query in queries if query.startswith("INSERT INTO title_definitions")]
        assert len(record_title_writes) <= 2
        assert len(definition_writes) <= 2

    async with build_edit_session(sessions) as session:
        # Publication accepts only the active revision.
        await session.execute(update(RulesRevision).values(activated_at=None))
        next_rules_revision = RulesRevision(
            rules_source_digest="next-test-rules_revision",
            ranking_version="next",
            title_format_version="same",
            activated_at=Instant.now(),
        )
        session.add(next_rules_revision)
        await session.flush()
        next_rules_revision_id = next_rules_revision.id
        version_id = await session.scalar(select(Version.id).where(Version.data_version == 3953))
    assert version_id is not None
    next_batch = replace(
        batch,
        rules_revision_id=next_rules_revision_id,
        records=batch.records[: len(RecordCriterion)],
        affected_categories=frozenset(),
    )
    next_batch = batch_with_records(next_batch, next_batch.records)
    await transact(records, lambda uow: uow.record_publication.publish(next_batch), commit=True)
    current = tuple(replace(record, version_id=version_id) for record in next_batch.records)
    await transact(
        records,
        lambda uow: uow.record_publication.publish(
            batch_with_records(replace(next_batch, affected_categories=frozenset()), current)
        ),
        commit=True,
    )
    async with sessions() as session:
        next_definitions = (
            await session.scalars(
                select(RecordDefinition)
                .options(selectinload(RecordDefinition.title).selectinload(TimelineTitle.category))
                .where(RecordDefinition.rules_revision_id == next_rules_revision_id)
            )
        ).all()
    # A release publication words the same titles, so each title has one definition per revision.
    assert len(next_definitions) == len(RecordCriterion)
    for definition in next_definitions:
        previous_id, previous_title_id = original[(definition.criterion, definition.title.category.identity)]
        assert definition.id != previous_id
        assert definition.record_id == previous_title_id


async def test_unchanged_publication_preserves_ids_and_events(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    build_ids = await _doors(sessions, 1)
    records = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    revision = await transact(records, lambda uow: uow.record_settings.active_rules_revision_id(), commit=True)
    batch = _batch(revision, build_ids)
    await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    async with sessions() as session:
        before = (await session.execute(select(TimelineCurrent.id, TimelineCurrent.outcome_id))).all()
    with record_queries(sessions) as statements:
        summary = await transact(records, lambda uow: uow.record_publication.publish(batch), commit=True)
    assert summary.changed == 0
    assert not any(
        statement.startswith(("INSERT INTO record_timeline_current", "INSERT INTO record_timeline_publications"))
        for statement in statements
    )
    async with sessions() as session:
        after = (await session.execute(select(TimelineCurrent.id, TimelineCurrent.outcome_id))).all()
    assert after == before
    assert len(await _events(sessions)) == 1


async def _title_id(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as session:
        return (await session.scalars(select(TimelineTitle.id))).one()
