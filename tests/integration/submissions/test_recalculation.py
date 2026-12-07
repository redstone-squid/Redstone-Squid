"""Revision approval preserves identity and commits its receipt atomically."""

from dataclasses import replace
from functools import partial
from typing import Literal, override
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, Actor, UserActor
from squid.core.builds.application import BuildService
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.domain import BuildCategory, BuildSpec
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Build
from squid.core.errors import AuthorizationError, ConflictError
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_EDIT
from squid.core.permissions.models import PermissionGrant
from squid.core.submissions.application.recalculation import RecalculationProposalService
from squid.core.submissions.application.recalculation_values import (
    RecalculationProposal,
    RecalculationProposalFilters,
    RecalculationProposalSort,
    RecalculationProposalStatus,
)
from squid.core.submissions.infrastructure.recalculation import PostgresRecalculationProposals
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER, record_queries
from tests.support.submission_targets import seed_account_and_version, submission_build


class EditPolicy(BuildService):
    def __init__(self) -> None:
        self.allowed = True

    @override
    async def authorize_edit(self, build: Build, *, actor: Actor, uow: BuildUnitOfWork | None = None) -> None:
        if not self.allowed:
            raise AuthorizationError


async def prepared_proposal(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[UnitOfWorkFactory[SqlAlchemyUnitOfWork], RecalculationProposal, Build, UserActor, EditPolicy]:
    owner = await seed_account_and_version(sessions)
    builds = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    build = submission_build(BuildCategory.DOOR, owner)
    await transact(
        builds,
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    before = BuildState.of(build).document()
    spec = BuildSpec(dimensions=(9, None, None)).with_category(BuildCategory.DOOR)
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
        lambda uow: uow.builds.get_by_id(build.id or 0),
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
        lambda uow: uow.builds.get_by_id(build.id or 0),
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
        lambda uow: uow.builds.get_by_id(build.id or 0),
    )
    assert saved is not None
    assert saved.width == 3
    retained = await transact(repository, lambda uow: uow.recalculation_proposals.get(proposal.id))
    assert retained is not None
    assert retained.applied_revision is None


async def test_first_target_match_is_immutable(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:

    repository, proposal, _, _, _ = await prepared_proposal(migrated_session_factory)
    with pytest.raises(ConflictError):
        await transact(
            repository,
            lambda uow: uow.recalculation_proposals.match(
                replace(proposal, expected_revision=(proposal.expected_revision or 0) + 1)
            ),
            commit=True,
        )


@pytest.mark.parametrize("role", ["owner", "requester", "staff"])
async def test_history_authorizes_loaded_proposals_without_per_row_queries(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    role: Literal["owner", "requester", "staff"],
) -> None:
    repository, original, _, owner, builds = await prepared_proposal(migrated_session_factory)
    async with build_edit_session(migrated_session_factory) as session:
        requester, staff = Account(), Account()
        session.add_all((requester, staff))
        await session.flush()
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_EDIT.name, effect=1, subject_account_id=staff.id))
    proposals = tuple(
        [
            await transact(
                repository,
                lambda uow, index=index: uow.recalculation_proposals.create(
                    replace(
                        original,
                        id=uuid4(),
                        source_message_id=456,
                        requested_by_account_id=requester.id,
                        created_at=original.created_at.add(seconds=index),
                    )
                ),
                commit=True,
            )
            for index in range(3)
        ]
    )
    actor = {
        "owner": owner,
        "requester": UserActor(account_id=requester.id),
        "staff": UserActor(account_id=staff.id),
    }[role]
    service = RecalculationProposalService(
        builds, PermissionService(uow_factory=repository), uow_factory=repository, actor=actor
    )

    with record_queries(migrated_session_factory) as statements:
        history = await service.list_for_source(456)

    assert [row.id for row in history.items] == [proposal.id for proposal in reversed(proposals)]
    assert sum("FROM submission_revision_proposals" in statement for statement in statements) == 1
    assert sum("FROM permission_epoch" in statement for statement in statements) == (1 if role == "staff" else 0)
    assert await service.get(history.items[0].id) == history.items[0]


async def test_history_refuses_a_list_containing_another_accounts_proposal(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository, proposal, _, owner, builds = await prepared_proposal(migrated_session_factory)
    async with build_edit_session(migrated_session_factory) as session:
        other = Account()
        session.add(other)
        await session.flush()
    foreign = await transact(
        repository,
        lambda uow: uow.recalculation_proposals.create(
            replace(proposal, id=uuid4(), owner_account_id=other.id, requested_by_account_id=other.id)
        ),
        commit=True,
    )
    service = RecalculationProposalService(
        builds, PermissionService(uow_factory=repository), uow_factory=repository, actor=owner
    )

    assert (await service.get(proposal.id)).id == proposal.id
    with pytest.raises(AuthorizationError):
        await service.get(foreign.id)
    with pytest.raises(AuthorizationError):
        await service.list_for_source(proposal.source_message_id)
    assert (await service.list_for_source(999)).total == 0


def revision_service(
    factory: UnitOfWorkFactory[SqlAlchemyUnitOfWork], builds: BuildService
) -> partial[RecalculationProposalService]:
    return partial(RecalculationProposalService, builds, PermissionService(uow_factory=factory), uow_factory=factory)


async def test_staff_list_filters_by_status_and_build_and_pages_oldest_first(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository, original, build, owner, builds = await prepared_proposal(migrated_session_factory)
    async with build_edit_session(migrated_session_factory) as session:
        staff = Account()
        session.add(staff)
        await session.flush()
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_EDIT.name, effect=1, subject_account_id=staff.id))
    past = original.created_at.subtract(hours=1)
    variants = {
        "older_pending": replace(original, id=uuid4(), created_at=past.subtract(hours=1)),
        "expired": replace(original, id=uuid4(), created_at=past.subtract(hours=2), expires_at=past),
        "unmatched": replace(
            original, id=uuid4(), build_id=None, expected_revision=None, before={}, after={}, created_at=past
        ),
        "applied": replace(original, id=uuid4(), created_at=past.subtract(hours=3)),
    }
    for proposal in variants.values():
        await transact(repository, lambda uow, p=proposal: uow.recalculation_proposals.create(p), commit=True)
    await transact(
        repository,
        lambda uow: uow.recalculation_proposals.mark_approved(
            variants["applied"].id, account_id=original.owner_account_id, revision=1
        ),
        commit=True,
    )
    service = revision_service(repository, builds)
    context = ActingContext.direct(UserActor(account_id=staff.id))
    pending = RecalculationProposalFilters((RecalculationProposalStatus.PENDING,))

    first = await service(actor=context.effective).list_page(
        pending, sort=RecalculationProposalSort.OLDEST, page_size=2
    )
    assert first.next is not None
    second = await service(actor=context.effective).list_page(
        pending, sort=RecalculationProposalSort.OLDEST, selector=first.next.selector(), page_size=2
    )

    assert [row.id for row in first.items + second.items] == [
        variants["older_pending"].id,
        variants["unmatched"].id,
        original.id,
    ]
    assert first.total == 3
    assert second.next is None
    applied = await service(actor=context.effective).list_page(
        RecalculationProposalFilters((RecalculationProposalStatus.APPLIED,))
    )
    expired = await service(actor=context.effective).list_page(
        RecalculationProposalFilters((RecalculationProposalStatus.EXPIRED,))
    )
    assert [row.id for row in applied.items] == [variants["applied"].id]
    assert [row.id for row in expired.items] == [variants["expired"].id]
    finished = await service(actor=context.effective).list_page(
        RecalculationProposalFilters((RecalculationProposalStatus.APPLIED, RecalculationProposalStatus.EXPIRED))
    )
    assert {row.id for row in finished.items} == {variants["applied"].id, variants["expired"].id}

    assert (
        await service(actor=context.effective).list_page(RecalculationProposalFilters(build_ids=(build.id,)))
    ).total == 4
    with pytest.raises(AuthorizationError):
        await service(actor=owner).list_page(pending)
