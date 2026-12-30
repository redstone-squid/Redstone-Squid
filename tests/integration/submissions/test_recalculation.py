"""Revision approval preserves identity and commits its receipt atomically."""

from dataclasses import replace
from functools import partial
from typing import override
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import UserActor
from squid.core.builds.application import BuildService
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.domain import BuildSpec
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build
from squid.core.errors import AuthorizationError
from squid.core.permissions.application import PermissionService
from squid.core.submissions.application.recalculation import RecalculationProposalService
from squid.core.submissions.application.recalculation_values import (
    RecalculationProposal,
)
from squid.core.submissions.infrastructure.recalculation import PostgresRecalculationProposals
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER
from tests.support.submission_targets import seed_account_and_version, submission_build


class EditPolicy(BuildService):
    def __init__(self) -> None:
        self.allowed = True

    @override
    async def authorize_edit(self, build: Build, *, uow: BuildUnitOfWork | None = None) -> None:
        if not self.allowed:
            raise AuthorizationError


async def prepared_proposal(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[UnitOfWorkFactory[SqlAlchemyUnitOfWork], RecalculationProposal, Build, UserActor, EditPolicy]:
    owner = await seed_account_and_version(sessions)
    builds = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    build = submission_build(BuildKind.DOOR, owner)
    await transact(
        builds,
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    before = BuildState.of(build).document()
    spec = BuildSpec(dimensions=(9, None, None)).with_category(BuildKind.DOOR)
    now = Instant.now()
    proposal = RecalculationProposal(
        uuid4(),
        uuid4(),
        owner,
        owner,
        123,
        spec,
        build.id,
        build.revision,
        before,
        {},
        now,
        now.add(days=7, days_assumed_24h_ok=True),
    )
    build.apply_spec(proposal.applied_to(build).spec)
    proposal = replace(proposal, after=BuildState.of(build).document())
    policy = EditPolicy()
    repository = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await transact(repository, lambda uow: uow.recalculation_proposals.create(proposal), commit=True)
    return repository, proposal, build, UserActor(account_id=owner), policy


async def test_approval_commits_once_and_preserves_build_identity(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository, proposal, build, actor, policy = await prepared_proposal(migrated_session_factory)
    result = await revision_service(repository, policy)(actor=actor)._approve_prepared(proposal, build)
    assert proposal.expected_revision is not None
    assert result.applied_revision == proposal.expected_revision + 1
    assert result.approved_by_account_id == actor.account_id
    replay = await revision_service(repository, policy)(actor=actor)._approve_prepared(proposal, build)
    assert replay == result
    saved = await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.builds.get(build.id or 0),
    )
    assert saved is not None
    assert saved.width == 9
    assert (saved.id, saved.category, saved.submitter_account_id, saved.submission_status) == (
        build.id,
        build.category,
        build.submitter_account_id,
        build.submission_status,
    )


async def test_stale_approval_retains_the_unapplied_proposal(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository, proposal, build, actor, policy = await prepared_proposal(migrated_session_factory)
    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    with pytest.raises(BuildRevisionMismatchError):
        await revision_service(repository, policy)(actor=actor)._approve_prepared(proposal, build)
    retained = await transact(repository, lambda uow: uow.recalculation_proposals.get(proposal.id))
    assert retained is not None
    assert retained.applied_revision is None


async def test_permission_is_rechecked_inside_approval_transaction(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository, proposal, build, actor, policy = await prepared_proposal(migrated_session_factory)
    policy.allowed = False
    with pytest.raises(AuthorizationError):
        await revision_service(repository, policy)(actor=actor)._approve_prepared(proposal, build)
    saved = await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.builds.get(build.id or 0),
    )
    assert saved is not None
    assert saved.width == 3


async def test_failed_receipt_rolls_back_the_build_edit(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository, proposal, build, actor, policy = await prepared_proposal(migrated_session_factory)
    # The receipt's account FK fails after the build write, exercising the enclosing transaction.
    original = PostgresRecalculationProposals.mark_approved

    async def invalid_receipt(
        self: PostgresRecalculationProposals, proposal_id: UUID, *, account_id: int, revision: int
    ) -> RecalculationProposal:
        return await original(self, proposal_id, account_id=999999, revision=revision)

    monkeypatch.setattr(PostgresRecalculationProposals, "mark_approved", invalid_receipt)

    with pytest.raises(IntegrityError):
        await revision_service(repository, policy)(actor=actor)._approve_prepared(proposal, build)
    saved = await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.builds.get(build.id or 0),
    )
    assert saved is not None
    assert saved.width == 3
    retained = await transact(repository, lambda uow: uow.recalculation_proposals.get(proposal.id))
    assert retained is not None
    assert retained.applied_revision is None


def revision_service(
    factory: UnitOfWorkFactory[SqlAlchemyUnitOfWork], builds: BuildService
) -> partial[RecalculationProposalService]:
    return partial(RecalculationProposalService, builds, PermissionService(uow_factory=factory), uow_factory=factory)
