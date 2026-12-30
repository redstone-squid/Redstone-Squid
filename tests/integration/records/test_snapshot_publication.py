"""Publication ordering and catch-up use captured inputs, not worker completion order."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from functools import partial
from typing import override
from unittest.mock import create_autospec
from uuid import uuid4

import anyio
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor, WorkerActor
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.form import CURRENT_SUBMISSION_SCHEMA_REVISION, SubmissionOrigin
from squid.core.builds.models import BuildVersion, Door, Entrance, Utility
from squid.core.records.application import RecordComputationService
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.preview import BuildProposal, CandidateCache, PreviewInputs, RecordPreviews
from squid.core.records.application.results import RecordResult
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import RECORD_KINDS
from squid.core.records.infrastructure.reads import release_outcome_at
from squid.core.records.models import (
    RecordCategoryMembership,
    RecordInputGeneration,
    RecordRecomputeQueueItem,
)
from squid.core.records.timeline_models import Record, RecordCategory, TimelineCurrent, TimelineOutcome
from squid.core.submissions.application.drafts import StoredDraft, SubmissionDraftService
from squid.core.submissions.application.reviews import SubmissionDetail, SubmissionStatus, SubmissionSummary
from squid.core.submissions.domain import DraftSnapshot
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.infrastructure.official import sync_official_tags
from squid.core.tags.models import TagDefinition, UnitDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.releases import declared


async def seed_door(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        door = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=2,
            door_height=2,
            width=10,
            height=10,
            depth=1,
        )
        session.add(door)
        await session.flush()
        return door.id


async def test_membership_is_shared_and_follows_a_build_to_its_new_category(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    worker = partial(RecordComputationService, uow_factory=factory, compute_limiter=anyio.CapacityLimiter(1))
    first, second = await seed_door(sessions), await seed_door(sessions)
    context = ActingContext.worker("test-membership")
    await worker(actor=context.effective).process_queue()
    async with sessions() as session:
        category = (await session.scalars(select(RecordCategoryMembership))).one()
        assert category.build_ids == [first, second]
        old_id = category.category_id
        old_category = await session.get_one(RecordCategory, old_id)
        old_key = old_category.identity

    async with build_edit_session(sessions) as session:
        door = await session.get(Door, second)
        assert door is not None
        door.door_width = 3

    async with factory() as uow:
        prior = await uow.record_publication.prior_publication(BuildKind.DOOR, frozenset({second}))
        assert prior.memberships == {second: frozenset({(None, old_key)})}

    await worker(actor=context.effective).process_queue()
    async with sessions() as session:
        rows = (await session.scalars(select(RecordCategoryMembership))).all()
        assert len(rows) == 2
        assert {row.category_id: row.build_ids for row in rows}[old_id] == [first]
        assert [row.build_ids for row in rows if row.category_id != old_id] == [[second]]


async def test_older_snapshot_cannot_replace_a_newer_publication(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    build_id = await seed_door(sessions)
    completed = datetime(2021, 1, 1, tzinfo=UTC)
    async with build_edit_session(sessions) as session:
        release = Version(edition="Java", label="1.20.0", sort_order=102000)
        latest = Version(edition="Java", label="1.21.0", sort_order=102100, breaks_compatibility=True)
        session.add_all((release, latest))
        await session.flush()
        door = await session.get(Door, build_id)
        assert door is not None
        door.completion_at = Instant(completed)
        door.release_declaration = declared(release.name)
        session.add(BuildVersion(build=door, version_id=release.id))
        await session.flush()
        await session.execute(select(func.refresh_build_compatibility(build_id)))
        release_id, latest_id = release.id, latest.id

    captured = anyio.Event()
    release = anyio.Event()
    old_results: list[RebuildSummary] = []
    inputs: list[RecordSnapshot] = []
    newer: RebuildSummary | None = None

    class BlockedComputation(RecordComputationService):
        @override
        async def _compute(self, snapshot: RecordSnapshot) -> ComputationBatch:
            inputs.append(snapshot)
            captured.set()
            await release.wait()
            return await super()._compute(snapshot)

    old = BlockedComputation(uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1))
    new = RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    )

    async def rebuild_old() -> None:
        old_results.append(await old.rebuild(kinds=(BuildKind.DOOR,)))

    with anyio.fail_after(20):
        async with anyio.create_task_group() as group:
            group.start_soon(rebuild_old)
            await captured.wait()
            assert inputs[0].sources[0].candidate.fixed_volume == 100
            async with build_edit_session(sessions) as session:
                door = await session.get(Door, build_id)
                assert door is not None
                door.width = 5
            newer = await new.rebuild(kinds=(BuildKind.DOOR,))
            release.set()

    assert newer is not None
    async with sessions() as session:
        outcome = partial(
            release_outcome_at,
            session,
            category=CategoryIdentity(DoorShape("2x2", "Door")),
            criterion=RecordCriterion.SMALLEST,
        )
        historical = await outcome(version_id=release_id, at=completed)
        assert historical is not None
        assert historical.measurements == {build_id: {"volume": 50, "timing": None}}
        assert await outcome(version_id=release_id) == historical
        assert await outcome(version_id=latest_id) is None
    assert newer.changed > 0
    assert old_results[0].changed == 0
    async with sessions() as session:
        generations = set(
            (await session.scalars(select(Record.input_generation).where(Record.fingerprint != b""))).all()
        )
        assert generations
        assert all(generation is not None and generation > inputs[0].input_generation for generation in generations)
        assert await _current_volumes(session) == {50}


async def test_source_edit_during_computation_survives_atomic_acknowledgement(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    build_id = await seed_door(sessions)

    # Isolate the door claim from the other work seeded by rule activation.
    async with factory() as uow:
        await uow.record_settings.active_rules_revision_id()
        await uow.commit()
    async with sessions.begin() as session:
        await session.execute(
            delete(RecordRecomputeQueueItem).where(RecordRecomputeQueueItem.build_kind != BuildKind.DOOR)
        )

    class EditingComputation(RecordComputationService):
        edited = False

        @override
        async def _compute(self, snapshot: RecordSnapshot) -> ComputationBatch:
            if not self.edited:
                async with build_edit_session(sessions) as session:
                    door = await session.get(Door, build_id)
                    assert door is not None
                    door.width = 5
                self.edited = True
            return await super()._compute(snapshot)

    computation = EditingComputation(
        uow_factory=factory, actor=WorkerActor(worker_name="test-worker"), compute_limiter=anyio.CapacityLimiter(1)
    )
    await computation.process_queue(limit=1)
    async with sessions() as session:
        pending = (
            await session.scalars(
                select(RecordRecomputeQueueItem).where(RecordRecomputeQueueItem.build_kind == BuildKind.DOOR)
            )
        ).one()
        assert pending.claim_token is None
        assert pending.build_id == build_id
        initial_generations = set((await session.scalars(select(Record.input_generation))).all())
        assert await _current_volumes(session) == {100}

    async with factory() as uow:
        records = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=100)).items]
        assert records
        assert all(record.refresh_pending for record in records)

    await computation.process_queue()
    async with factory() as uow:
        records = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=100)).items]
        assert records
        assert all(not record.refresh_pending and record.changed_at is not None for record in records)
    async with sessions() as session:
        assert (await session.scalars(select(RecordRecomputeQueueItem))).all() == []
        generations = set((await session.scalars(select(Record.input_generation))).all())
        assert min(g for g in generations if g is not None) > max(g for g in initial_generations if g is not None)
        assert await _current_volumes(session) == {50}


async def test_tag_changes_advance_all_input_generations(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with sessions() as session:
        before = dict(
            (await session.execute(select(RecordInputGeneration.build_kind, RecordInputGeneration.generation))).all()
        )
    async with sessions.begin() as session:
        # Records never compare community tags, so this one advances nothing.
        session.add(
            TagDefinition(
                stable_key="community_test",
                display_name="Test",
                authority=TagAuthority.USER,
                semantic_kind=TagSemanticKind.SHOWCASE,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )
        )
    async with sessions.begin() as session:
        session.add(UnitDefinition(key="test_record_unit", dimension="length", symbol="t", scale_to_base=Decimal(2)))
    async with sessions() as session:
        after = dict(
            (await session.execute(select(RecordInputGeneration.build_kind, RecordInputGeneration.generation))).all()
        )
        assert after == {kind: generation + 1 for kind, generation in before.items()}
        kinds = set((await session.scalars(select(RecordRecomputeQueueItem.build_kind))).all())
        assert kinds == set(RECORD_KINDS)


async def test_preview_saved_draft_and_historical_edit_without_publishing(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    incumbent = await seed_door(sessions)
    async with sessions.begin() as session:
        await sync_official_tags(session, OFFICIAL_TAGS)
        regular = await session.scalar(select(TagDefinition.id).where(TagDefinition.stable_key == "regular"))
        assert regular is not None
    async with build_edit_session(sessions) as session:
        door = await session.get_one(Door, incumbent)
        door.normal_opening_time, door.timing_convention = 10, TimingConvention.OLDEST
        await session.execute(
            text(
                "INSERT INTO build_tag_assignments (build_id,tag_id,value_type,origin) VALUES (:id,:tag,'none','submitted')"
            ),
            {"id": incumbent, "tag": regular},
        )
        await session.flush()
        revision = door.revision
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    computation = partial(
        RecordComputationService,
        uow_factory=factory,
        compute_limiter=anyio.CapacityLimiter(1),
    )
    ctx = ActingContext.direct(AnonymousActor())
    await computation(actor=ctx.effective).rebuild(kinds=(BuildKind.DOOR,))
    drafts = create_autospec(SubmissionDraftService, instance=True)
    views = create_autospec(ViewerQueries, instance=True)
    previews = RecordPreviews(
        computation(actor=ctx.effective),
        drafts,
        views,
        uow_factory=factory,
        candidates=CandidateCache(),
    )
    async with factory() as uow:
        captured = await uow.record_previews.capture(BuildProposal(incumbent, revision, {}), CandidateCache())
    assert isinstance(captured, PreviewInputs)
    assert captured.candidate.candidate.timing_variants[0].values[0] == 12
    now = Instant.now()
    key = uuid4()
    drafts.get_accessible.return_value = StoredDraft(
        DraftSnapshot(
            id=key,
            owner_account_id=1,
            schema_id="build",
            schema_revision=1,
            category="door",
            revision=4,
            answers={
                "door_orientation": "door",
                "opening_width": 2,
                "opening_height": 2,
                "capture_width": 2,
                "capture_height": 3,
                "capture_depth": 1,
            },
        ),
        SubmissionOrigin.WEB,
        now,
        now,
        now,
    )
    result = await previews.draft(key)
    smallest = next(row for row in result.records if row.criterion == "smallest" and row.release is None)
    assert result.revision == 4
    assert result.catalogue_name is not None
    assert result.catalogue_name.inline == "2x2 Door"
    assert smallest.outcome == "holds"
    assert smallest.record_id is not None
    async with sessions() as session:
        title = await session.get(Record, smallest.record_id, options=[selectinload(Record.category)])
    assert title is not None
    assert (title.category.identity, title.criterion) == (
        CategoryIdentity(DoorShape("2x2", "Door", (regular,))),
        "smallest",
    )
    assert smallest.edition == "Java"
    assert [holder.build_id for holder in smallest.current_holders] == [incumbent]
    assert next(delta.difference for delta in smallest.current_holders[0].deltas if delta.metric == "volume") == -94
    assert result.missing_fields == ("opening_time",)
    drafts.get_accessible.assert_awaited_once_with(key)
    # New drafts keep their family formula in answers, with no fixed opening required.
    draft = drafts.get_accessible.return_value
    drafts.get_accessible.return_value = replace(
        draft,
        snapshot=replace(
            draft.snapshot,
            schema_revision=CURRENT_SUBMISSION_SCHEMA_REVISION,
            answers={
                "door_orientation": "door",
                "door_expansion": {
                    "parameters": [
                        {
                            "name": "n",
                            "minimum": 1,
                            "maximum_kind": "unbounded",
                            "initial_steps": [],
                            "repeating_steps": [1],
                        }
                    ],
                    "branches": [
                        {"opening_width": "n", "opening_height": "2", "opening_depth": "1", "volume": "40+20n"}
                    ],
                },
            },
        ),
    )
    family = await previews.draft(key)
    assert family.missing_fields == ("opening_time",)
    award = next(row for row in family.records if row.record_id == smallest.record_id and row.release is None)
    assert award.outcome == "holds"
    assert next(delta.difference for delta in award.current_holders[0].deltas if delta.metric == "volume") == -20

    views.submission.return_value = SubmissionDetail(
        SubmissionSummary(
            key,
            incumbent,
            None,
            "edit",
            SubmissionStatus.PENDING,
            now.to_stdlib(),
            published=True,
            decided_revision=None,
        ),
        1,
        42,
        {"dimensions": [2, 3, 1]},
        1,
        {},
    )
    archived = await previews.submission(key, 42)
    views.submission.assert_awaited_once_with(key, review_session_id=42)
    # The incumbent already holds its record and keeps it, so the edit changes nothing.
    assert archived.compared
    assert archived.records == archived.left == ()
    async with sessions() as session:
        stored = await session.get(Door, incumbent)
        assert stored is not None
        assert stored.width == 10


async def _current_volumes(session: AsyncSession) -> set[object]:
    """Return the volumes the current results' holders are measured at."""
    payloads = await session.scalars(
        select(TimelineOutcome.payload).join(TimelineCurrent, TimelineCurrent.outcome_id == TimelineOutcome.id)
    )
    outcomes = [RecordResult.from_payload(payload) for payload in payloads]
    return {measured.get("volume") for outcome in outcomes for measured in outcome.measurements.values()}


async def test_typed_entrance_and_utility_publish_in_separate_categories(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    async with sessions.begin() as session:
        await sync_official_tags(session, OFFICIAL_TAGS)
        account = Account()
        session.add(account)
    async with build_edit_session(sessions) as session:
        entrance = Entrance(door_width=2, door_height=3, normal_opening_time=8)
        utility = Utility()
        for build, key in ((entrance, "hidden_staircase"), (utility, "crafting_bench")):
            build.submitter_account_id = account.id
            build.submission_status = BuildStatus.APPROVED
            build.width, build.height, build.depth = 4, 5, 2
            session.add(build)
            await session.flush()
            tag_id = await session.scalar(select(TagDefinition.id).where(TagDefinition.stable_key == key))
            await session.execute(
                text(
                    "INSERT INTO build_tag_assignments (build_id,tag_id,value_type,origin) VALUES (:id,:tag,'none','moderated')"
                ),
                {"id": build.id, "tag": tag_id},
            )
    computation = RecordComputationService(
        uow_factory=factory, actor=TEST_WORKER.effective, compute_limiter=anyio.CapacityLimiter(1)
    )
    await computation.rebuild(kinds=(BuildKind.ENTRANCE, BuildKind.UTILITY))
    async with factory() as uow:
        rows = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=100)).items]
        records = {(row.build_kind, row.criterion): row.holder_build_ids for row in rows}
        assert records[BuildKind.ENTRANCE, RecordCriterion.FASTEST] == (entrance.id,)
        assert records[BuildKind.UTILITY, RecordCriterion.SMALLEST] == (utility.id,)
        assert (BuildKind.UTILITY, RecordCriterion.FASTEST) not in records
