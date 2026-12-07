"""Permission history preserves policy and audits inside the shared graph transaction."""

from collections.abc import Callable
from functools import partial

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, Actor, UserActor
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import EditCommand, Revision, RevisionConflictError
from squid.core.errors import AuthorizationError, ConflictError, InvalidStateError
from squid.core.permissions.application.administration import PermissionAdministrationService
from squid.core.permissions.application.edits import (
    ASSIGNMENT_EDIT,
    BULK_ASSIGNMENT_EDIT,
    GRANT_EDIT,
    INCLUDE_EDIT,
    PATTERN_EDIT,
    PERMISSION_GRAPH,
    RANK_EDIT,
    ROLE_CREATE,
    ROLE_DELETE,
    AssignmentBatch,
    AssignmentValues,
    GrantValues,
    IncludeValues,
    PatternValues,
    PermissionAssignmentBatchEdit,
    PermissionAssignmentEdit,
    PermissionGrantEdit,
    PermissionIncludeEdit,
    PermissionPatternEdit,
    PermissionRankEdit,
    PermissionRoleCreation,
    PermissionRoleDeletion,
    PermissionValues,
    RankValues,
    RoleDeletionValues,
    RolePresenceValues,
)
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain import Effect
from squid.core.permissions.domain.catalogue import PERM_NODE_VIEW, ROLE_DEFINITION_MANAGE
from squid.core.permissions.domain.models import AccountGrantSubject, PermissionSubjectFilters
from squid.core.permissions.models import PermissionAuditEntry
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER, acting_as


async def setup(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[
    UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    Callable[..., PermissionAdministrationService],
    Callable[..., EditExecutor[SqlAlchemyUnitOfWork]],
    Actor,
    int,
]:
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    admin = partial(PermissionAdministrationService, PermissionService(uow_factory=factory), uow_factory=factory)

    def executor(*, context: ActingContext) -> EditExecutor[SqlAlchemyUnitOfWork]:
        bound = admin(actor=context.effective)
        return EditExecutor(
            acting_as(factory, context),
            {
                GRANT_EDIT: PermissionGrantEdit(bound),
                BULK_ASSIGNMENT_EDIT: PermissionAssignmentBatchEdit(bound),
                ASSIGNMENT_EDIT: PermissionAssignmentEdit(bound),
                RANK_EDIT: PermissionRankEdit(bound),
                PATTERN_EDIT: PermissionPatternEdit(bound),
                INCLUDE_EDIT: PermissionIncludeEdit(bound),
                ROLE_CREATE: PermissionRoleCreation(bound),
                ROLE_DELETE: PermissionRoleDeletion(bound),
            },
        )

    async with sessions.begin() as session:
        owner, subject = Account(), Account()
        session.add_all((owner, subject))
        await session.flush()
    return factory, admin, executor, UserActor(account_id=owner.id, is_bot_owner=True), subject.id


async def command(
    admin: Callable[..., PermissionAdministrationService], kind: str, values: PermissionValues
) -> EditCommand:
    return EditCommand(
        kind,
        (
            Revision(
                PERMISSION_GRAPH,
                await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).revision(),
            ),
        ),
        values.edit_values(),
    )


async def test_permission_commands_undo_redo_and_final_role_deletion(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory, admin, executor, owner, subject = await setup(migrated_session_factory)
    role_id = await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).reserve_role_identity()
    created = await executor(context=ActingContext.direct(owner)).execute(
        await command(
            admin, ROLE_CREATE, RolePresenceValues(role_id=role_id, slug="history-role", name="History role", rank=1)
        )
    )
    assert created.receipt is not None
    assert (await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).role("history-role")).id == role_id
    undone = await executor(context=ActingContext.direct(owner)).execute(
        created.receipt.undo(created.outcome.revisions)
    )
    assert undone.receipt is not None
    assert role_id not in {
        role.id for role in await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).roles()
    }
    restored = await executor(context=ActingContext.direct(owner)).execute(
        created.receipt.redo(undone.outcome.revisions)
    )
    assert restored.receipt is not None
    assert (await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).role("history-role")).id == role_id
    included = await admin(actor=owner).create_role(slug="included-role", name="Included role", rank=0)
    changes: tuple[tuple[str, PermissionValues], ...] = (
        (RANK_EDIT, RankValues(role_id=role_id, rank=10)),
        (PATTERN_EDIT, PatternValues(role_id=role_id, pattern=PERM_NODE_VIEW.name, mode=1)),
        (INCLUDE_EDIT, IncludeValues(role_id=role_id, included_id=included.id)),
        (GRANT_EDIT, GrantValues(account_id=subject, pattern=PERM_NODE_VIEW.name, effect=Effect.ALLOW)),
        (ASSIGNMENT_EDIT, AssignmentValues(role_id=role_id, account_id=subject)),
    )
    last = restored
    for kind, values in changes:
        saved_command = await command(admin, kind, values)
        saved = await executor(context=ActingContext.direct(owner)).execute(saved_command)
        assert saved.receipt is not None
        assert (await executor(context=ActingContext.direct(owner)).execute(saved_command)).replayed
        reversed_result = await executor(context=ActingContext.direct(owner)).execute(
            saved.receipt.undo(saved.outcome.revisions)
        )
        assert reversed_result.receipt is not None
        last = await executor(context=ActingContext.direct(owner)).execute(
            saved.receipt.redo(reversed_result.outcome.revisions)
        )
        assert last.receipt is not None
        assert last.receipt.after == saved.receipt.after
        assert (
            await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).revision()
            == last.outcome.revisions[0].value
        )
    with pytest.raises(ConflictError):
        await executor(context=ActingContext.direct(owner)).execute(restored.receipt.undo(last.outcome.revisions))
    assert last.receipt is not None
    async with migrated_session_factory() as session:
        audits = await session.scalar(select(func.count()).select_from(PermissionAuditEntry))
    noop = await executor(context=ActingContext.direct(owner)).execute(
        await command(admin, ASSIGNMENT_EDIT, changes[-1][1])
    )
    assert not noop.outcome.changed
    async with migrated_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(PermissionAuditEntry)) == audits
    await admin(actor=owner).set_rank(
        await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).role("history-role"),
        11,
    )
    with pytest.raises(RevisionConflictError):
        await executor(context=ActingContext.direct(owner)).execute(last.receipt.undo(last.outcome.revisions))
    deleted = await executor(context=ActingContext.direct(owner)).execute(
        await command(admin, ROLE_DELETE, RoleDeletionValues(role_id=role_id))
    )
    assert deleted.receipt is not None
    assert deleted.receipt.final
    with pytest.raises(InvalidStateError):
        deleted.receipt.undo(deleted.outcome.revisions)
    assert role_id not in {
        role.id for role in await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).roles()
    }
    assert (
        await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).assignments_for(
            filters=PermissionSubjectFilters.for_subject(account_id=subject)
        )
        == ()
    )


async def test_permission_commands_resolve_current_rank_and_authority_even_for_noops(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory, admin, executor, owner, subject = await setup(migrated_session_factory)
    guardian = await admin(actor=owner).create_role(slug="guardian-role", name="Guardian", rank=100)
    target = await admin(actor=owner).create_role(slug="editable-role", name="Editable", rank=1)
    await admin(actor=owner).assign(guardian, subject=AccountGrantSubject(subject))
    await admin(actor=owner).grant(pattern=ROLE_DEFINITION_MANAGE.name, subject=AccountGrantSubject(subject))
    actor = UserActor(account_id=subject)
    saved = await executor(context=ActingContext.direct(actor)).execute(
        await command(admin, RANK_EDIT, RankValues(role_id=target.id, rank=10))
    )
    assert saved.receipt is not None
    with pytest.raises(AuthorizationError):
        await executor(context=ActingContext.direct(actor)).execute(
            await command(admin, RANK_EDIT, RankValues(role_id=target.id, rank=100))
        )
    await admin(actor=owner).revoke(pattern=ROLE_DEFINITION_MANAGE.name, subject=AccountGrantSubject(subject))
    current = (
        Revision(
            PERMISSION_GRAPH,
            await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).revision(),
        ),
    )
    with pytest.raises(AuthorizationError):
        await executor(context=ActingContext.direct(actor)).execute(saved.receipt.undo(current))
    with pytest.raises(AuthorizationError):
        await executor(context=ActingContext.direct(actor)).execute(
            await command(admin, RANK_EDIT, RankValues(role_id=target.id, rank=10))
        )


async def test_multi_recipient_assignment_undo_preserves_existing_membership(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, admin, executor, owner, subject = await setup(migrated_session_factory)
    role = await admin(actor=owner).create_role(slug="reviewers", name="Reviewers", rank=1)
    await admin(actor=owner).assign(role, subject=AccountGrantSubject(subject), scope_guild_id=42)
    values = AssignmentBatch(
        assignments=(
            AssignmentValues(account_id=subject, role_id=role.id, guild_id=42, scope_guild_id=42),
            AssignmentValues(discord_role_id=99, role_id=role.id, guild_id=42, scope_guild_id=42),
        )
    )
    result = await executor(context=ActingContext.direct(owner)).execute(
        await command(admin, BULK_ASSIGNMENT_EDIT, values)
    )
    assert result.receipt is not None
    assert await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).assignments_for(
        filters=PermissionSubjectFilters.for_subject(discord_role_id=99, guild_id=42)
    )
    await executor(context=ActingContext.direct(owner)).execute(result.receipt.undo(result.outcome.revisions))
    assert await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).assignments_for(
        filters=PermissionSubjectFilters.for_subject(account_id=subject, guild_id=42)
    )
    assert not await admin(actor=UserActor(discord_user_id=42, is_bot_owner=True)).assignments_for(
        filters=PermissionSubjectFilters.for_subject(discord_role_id=99, guild_id=42)
    )
