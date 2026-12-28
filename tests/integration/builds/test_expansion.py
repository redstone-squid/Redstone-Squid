"""Expandable facts survive PostgreSQL storage, history, and retained drafts."""

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.measurements import BuildSize, DoorMeasurements
from squid.core.builds.history_models import BuildHistorySnapshot
from squid.core.builds.models import Door
from squid.core.records.domain import BuildKind
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.expansion import expansion_document


async def test_expansion_round_trip_history_and_record_exclusion(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    document = expansion_document()
    async with sessions.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow, uow.builds.editing(actor="test", source="test"):
        build = Door(
            submitter_account_id=account_id,
            submission_status=BuildStatus.APPROVED,
            scaling=ExpandableDoor(
                document, DoorMeasurements(door_dimensions=(6, 3, None), size=BuildSize(dimensions=(9, 6, 2)))
            ),
            orientation="Door",
        )
        await uow.builds.save(build)
        await uow.commit()
        build_id = build.id
    async with sessions() as session:
        loaded = await session.get(Door, build_id)
        assert loaded is not None
        assert loaded.scaling == build.scaling
        snapshot = await session.scalar(select(BuildHistorySnapshot).where(BuildHistorySnapshot.build_id == build_id))
        assert snapshot is not None
        door = snapshot.snapshot["doors"]
        assert isinstance(door, dict)
        # History describes the pictured door the same way for every form.
        assert (door["expansion"], door["door_width"]) == (document.model_dump(mode="json"), 6)
        common = snapshot.snapshot["build"]
        assert isinstance(common, dict)
        assert common["width"] == 9
        # The loader keeps the family but none of its sample measurements.
        [candidate] = await PostgresRecordCandidateRepository(lambda: session).list_confirmed(BuildKind.DOOR)
        assert candidate.parameterization == document
        assert candidate.candidate.fixed_volume is None
        assert candidate.candidate.timing_variants == ()
        assert candidate.door_opening is None
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow, uow.builds.editing(actor="test", source="test"):
        loaded = await uow.builds.get_for_update(build_id)
        assert isinstance(loaded, Door)
        spec = loaded.spec()
        assert spec.door is not None
        loaded.apply_spec(replace(spec, details=replace(spec.door, parameterization=None)))
        await uow.commit()
    async with sessions() as session:
        snapshots = list(await session.scalars(select(BuildHistorySnapshot).order_by(BuildHistorySnapshot.id)))
        assert len(snapshots) >= 2
        last_door = snapshots[-1].snapshot["doors"]
        assert isinstance(last_door, dict)
        assert last_door["expansion"] is None
        candidates = await PostgresRecordCandidateRepository(lambda: session).list_confirmed(BuildKind.DOOR)
        assert len(candidates) == 1
        assert candidates[0].candidate.fixed_volume == 108


async def test_live_lookup_loads_families_without_sample_dimensions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        family = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            scaling=ExpandableDoor(expansion_document(), DoorMeasurements(normal_opening_time=1)),
            orientation="Door",
            completion_at=Instant.now(),
        )
        fixed = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=6,
            door_height=3,
            width=9,
            height=6,
            depth=2,
        )
        pending = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.PENDING,
            scaling=ExpandableDoor(expansion_document()),
            orientation="Door",
        )
        session.add_all([family, fixed, pending])
        await session.flush()
        family_id, fixed_id = family.id, fixed.id
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        candidates = await uow.record_candidates.list_for_door_widths(3, 1, "Door", None, minimum=6, maximum=6)
        assert {candidate.candidate.build_id for candidate in candidates} == {family_id, fixed_id}
        loaded = next(candidate for candidate in candidates if candidate.candidate.build_id == family_id)
        assert loaded.parameterization == expansion_document()
        assert loaded.candidate.fixed_volume is None
        assert loaded.candidate.timing_variants == ()
        assert loaded.candidate.completion_at is None
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        candidates = await uow.record_candidates.list_for_door_widths(3, 1, "Door", None, minimum=9999, maximum=9999)
        assert [candidate.candidate.build_id for candidate in candidates] == [family_id]
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        assert await uow.record_candidates.list_for_door_widths(3, 1, "Skydoor", None, minimum=6, maximum=6) == ()
