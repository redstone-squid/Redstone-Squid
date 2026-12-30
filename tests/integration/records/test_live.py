"""Record candidates come from confirmed facts read in one snapshot."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionParameter,
    ExpansionTiming,
)
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.models import BuildUnresolvedTag, Door, Extender
from squid.core.records.domain import BuildKind
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from tests.support.build_edits import build_edit_session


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
        candidates = await repository.list_for_door_opening((6, 3, 1), "Door")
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
            sources = await records.list_for_door_opening((6, 3, 1), "Door")
    assert sources[0].candidate.fixed_volume == 100
    assert sources[0].candidate.timing_variants[0].values[0] == 10
    monkeypatch.setattr(PostgresRecordCandidateRepository, "_version_ids", original_versions)
    async with sessions() as session:
        sources = await PostgresRecordCandidateRepository(lambda: session).list_for_door_opening((6, 3, 1), "Door")
    assert sources[0].candidate.fixed_volume == 200
    assert sources[0].candidate.timing_variants[0].values[0] == 1
