"""Live door range lookups use confirmed source facts without growing the record catalogue."""

from datetime import UTC, datetime
from functools import partial

import anyio
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionParameter,
    ExpansionTiming,
)
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.models import BuildUnresolvedTag, BuildVersion, Door, Extender
from squid.core.door_ranges.application.analysis import DoorRangeQuery
from squid.core.door_ranges.application.publication import RangePublicationService
from squid.core.door_ranges.infrastructure.analyzer import SubprocessRangeAnalyzer
from squid.core.permissions.application.services import PermissionService
from squid.core.records.application.doors.live import DoorRecordLookup, evaluate_door_record
from squid.core.records.domain import BuildKind
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from squid.core.records.models import (
    ComputationRun,
    RecordDefinition,
    RecordRecomputeQueueItem,
    RulesRevision,
)
from squid.core.records.timeline_models import TimelineTitle
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER, record_queries
from tests.support.public_builds import public_builds
from tests.support.releases import declared


def document() -> DoorParameterization:
    return DoorParameterization(
        parameters=(
            ExpansionParameter(
                name="n",
                minimum=1,
                maximum_kind="unbounded",
                initial_steps=(),
                repeating_steps=(1,),
            ),
        ),
        branches=(
            ExpansionBranch(
                opening_width="n",
                opening_height="3",
                opening_depth="1",
                volume="10ceil(n/2)",
                timings=(ExpansionTiming(method="opening", expression="floor(n/2)", unit="game_tick"),),
            ),
        ),
    )


async def test_unknown_patterns_exclude_builds_from_record_candidates(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        door = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=6,
            door_height=3,
        )
        family = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            scaling=ExpandableDoor(document()),
            unresolved_tags=BuildUnresolvedTag.from_names(UnresolvedTags(patterns=("Spiral",))),
        )
        extender = Extender(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Horizontal",
            extension_length=2,
            extender_type="Regular",
            unresolved_tags=BuildUnresolvedTag.from_names(UnresolvedTags(patterns=("Spiral",))),
        )
        session.add_all([door, family, extender])

    async with sessions() as session:
        repository = PostgresRecordCandidateRepository(lambda: session)
        assert [row.candidate.build_id for row in await repository.list_confirmed(BuildKind.DOOR)] == [door.id]
        assert not await repository.list_confirmed(BuildKind.EXTENDER)

    async with sessions() as session:
        repository = PostgresRecordCandidateRepository(lambda: session)
        candidates = await repository.list_for_door_widths(3, 1, "Door", None, minimum=6, maximum=6)
        assert [row.candidate.build_id for row in candidates] == [door.id]


@pytest.mark.parametrize("publication", [False, True])
async def test_lookup_snapshot_does_not_mix_concurrent_measurement_edits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    publication: bool,
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        fixed = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=6,
            door_height=3,
            width=10,
            height=10,
            depth=1,
            normal_opening_time=10,
        )
        session.add(fixed)
        await session.flush()
        build_id = fixed.id
    original_versions = PostgresRecordCandidateRepository._version_ids

    async def edit_before_version_read(
        self: PostgresRecordCandidateRepository,
        build_ids: tuple[int, ...],
    ) -> dict[int, frozenset[int]]:
        session = self._active_session()
        assert await session.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        assert await session.scalar(text("SHOW transaction_read_only")) == ("off" if publication else "on")
        async with build_edit_session(sessions) as editor:
            build = await editor.get(Door, build_id)
            assert build is not None
            build.width = 20
            build.normal_opening_time = 1
        return await original_versions(self, build_ids)

    monkeypatch.setattr(PostgresRecordCandidateRepository, "_version_ids", edit_before_version_read)
    async with sessions() as session:
        records = PostgresRecordCandidateRepository(lambda: session)
        if publication:
            await records.begin_computation()
            sources = await records.list_confirmed(BuildKind.DOOR)
        else:
            sources = await records.list_for_door_widths(3, 1, "Door", None, minimum=6, maximum=6)
    assert sources[0].candidate.fixed_volume == 100
    assert sources[0].candidate.timing_variants[0].values[0] == 10
    monkeypatch.setattr(PostgresRecordCandidateRepository, "_version_ids", original_versions)
    async with sessions() as session:
        sources = await PostgresRecordCandidateRepository(lambda: session).list_for_door_widths(
            3, 1, "Door", None, minimum=6, maximum=6
        )
    assert sources[0].candidate.fixed_volume == 200
    assert sources[0].candidate.timing_variants[0].values[0] == 1


async def test_width_lookup_reads_stored_families_and_fixed_exceptions_without_writes(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        version = Version(edition="Java", label="1.21.0", sort_order=102100)
        session.add_all([account, version])
        await session.flush()
        family = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            scaling=ExpandableDoor(document()),
            build_versions=[BuildVersion(version_id=version.id)],
            release_declaration=declared("Java 1.21.0"),
        )
        fixed = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=6,
            door_height=3,
            width=1,
            height=1,
            depth=1,
            build_versions=[BuildVersion(version_id=version.id)],
            release_declaration=declared("Java 1.21.0"),
        )
        other_version = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=9,
            door_height=3,
            width=1,
            height=1,
            depth=1,
        )
        pending = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.PENDING,
            orientation="Door",
            scaling=ExpandableDoor(DoorParameterization(raw_description="not reviewed")),
            build_versions=[BuildVersion(version_id=version.id)],
            release_declaration=declared("Java 1.21.0"),
        )
        session.add_all([family, fixed, other_version, pending])
        await session.flush()
        family_id, fixed_id, version_id = family.id, fixed.id, version.id
    models = (TimelineTitle, RecordDefinition, ComputationRun, RulesRevision, RecordRecomputeQueueItem)
    async with sessions() as session:
        before = [await session.scalar(select(func.count()).select_from(model)) for model in models]
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service = RangePublicationService(
        PermissionService(uow_factory=factory),
        uow_factory=factory,
        analyzer=SubprocessRangeAnalyzer(),
        builds=public_builds(factory),
        actor=AnonymousActor(),
        publishing=anyio.CapacityLimiter(1),
        live_lookups=anyio.CapacityLimiter(2),
    )
    with record_queries(sessions) as statements:
        result = await service.lookup(DoorRangeQuery(height=3, version_id=version_id))
        assert result.analysis.status is RegionAnalysisStatus.EXACT
        assert {c.build_id for c in result.configurations} == {family_id, fixed_id}
        for width in (1, 2, 5, 6, 7, 9, 9999):
            region = next(r for r in result.analysis.regions if r.domain.contains(width))
            async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
                sources = await uow.record_candidates.list_for_door_widths(
                    3, 1, "Door", version_id, minimum=width, maximum=width
                )
            expected = evaluate_door_record(
                DoorRecordLookup(opening=(width, 3, 1), version_id=version_id), sources, evaluated_at=datetime.now(UTC)
            )
            assert region.resolution == expected.resolution
        clipped = await service.lookup(
            DoorRangeQuery(
                height=3,
                minimum=7,
                maximum=9999,
                version_id=version_id,
            )
        )
        assert {c.build_id for c in clipped.configurations} == {family_id}
        assert all(r.resolution.holder_ids == (family_id,) for r in clipped.analysis.regions)
        empty = await service.lookup(DoorRangeQuery(height=3, orientation="Skydoor"))
        assert empty.analysis.status is RegionAnalysisStatus.EXACT
        assert not empty.analysis.regions[0].resolution
    assert not any(statement.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE")) for statement in statements)
    async with sessions() as session:
        after = [await session.scalar(select(func.count()).select_from(model)) for model in models]
    assert after == before
