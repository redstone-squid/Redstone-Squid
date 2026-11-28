"""Profile receipts fence identity changes, consent, and final unlinking."""

from functools import partial
from unittest.mock import AsyncMock
from uuid import UUID

import anyio
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.application.edits import (
    PROFILE_CLEAR,
    PROFILE_EDIT,
    UNLINK_EDIT,
    VISIBILITY_EDIT,
    AccountProfileClear,
    AccountProfileEdit,
    AccountUnlinkEdit,
    AccountVisibilityEdit,
    account_target,
)
from squid.core.accounts.domain import PrivacyNoticeReceipt, ProfileUpdate
from squid.core.accounts.errors import LastIdentityError
from squid.core.accounts.models import AccountIdentity, ProfileClearAudit
from squid.core.actors import ActingContext, UserActor
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import EditCommand, EditResult, EditValues, Revision, RevisionConflictError
from squid.core.errors import AuthorizationError
from squid.core.permissions.application.services import PermissionService
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork


async def test_profile_and_identity_compete_on_one_revision_and_undo_checks_current_consent(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, verification_code_pepper="test-pepper")
    permissions = PermissionService(uow_factory=factory)
    executor = EditExecutor(
        factory, {PROFILE_EDIT: AccountProfileEdit(permissions), VISIBILITY_EDIT: AccountVisibilityEdit(permissions)}
    )
    async with factory() as uow:
        account = await uow.accounts.create(
            consent=PrivacyNoticeReceipt.grant_current(), identities=(AccountIdentity.discord(999),)
        )
        await uow.commit()
    actor = UserActor(account_id=account.id)
    expected = (Revision(account_target(account.id), account.revision),)
    outcomes: list[EditResult | RevisionConflictError] = []

    async def run(kind: str, values: EditValues) -> None:
        try:
            outcomes.append(
                await executor.execute(EditCommand(kind, expected, values), context=ActingContext.direct(actor))
            )
        except RevisionConflictError as error:
            outcomes.append(error)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(run, PROFILE_EDIT, EditValues.of({"display_name": "  Builder  "}))
        tasks.start_soon(
            run, VISIBILITY_EDIT, EditValues.of({"identity_id": account.identities[0].id, "is_public": False})
        )
    saved = next(result for result in outcomes if isinstance(result, EditResult))
    assert sum(isinstance(result, RevisionConflictError) for result in outcomes) == 1
    assert saved.receipt is not None
    if saved.receipt.command.kind == PROFILE_EDIT:
        assert saved.receipt.after.unpack()["display_name"] == "Builder"
    with pytest.raises(AuthorizationError):
        await executor.execute(
            saved.receipt.undo(saved.outcome.revisions),
            context=ActingContext.direct(UserActor(account_id=account.id + 1)),
        )
    undone = await executor.execute(saved.receipt.undo(saved.outcome.revisions), context=ActingContext.direct(actor))
    assert undone.receipt is not None
    assert undone.outcome.revisions[0].value > saved.outcome.revisions[0].value
    # A provider update is a competing writer even when it changes no profile text.
    async with factory() as uow:
        await uow.accounts.set_identity_avatar_key(account.id, account.identities[0].id, "changed-avatar")
        await uow.commit()
    with pytest.raises(RevisionConflictError):
        await executor.execute(saved.receipt.redo(undone.outcome.revisions), context=ActingContext.direct(actor))
    async with factory() as uow:
        current = await uow.accounts.lock_for_edit(account.id)
        current.privacy_notice_version = None
        current.privacy_notice_acknowledged_at = None
        await uow.commit()
    await executor.execute(
        EditCommand(
            PROFILE_EDIT,
            (Revision(account_target(account.id), current.revision),),
            EditValues.of({"bio": "New"}),
        ),
        context=ActingContext.direct(actor),
    )


async def test_final_unlink_retains_profile_and_last_identity_guard(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, verification_code_pepper="test-pepper")
    executor = EditExecutor(factory, {UNLINK_EDIT: AccountUnlinkEdit(PermissionService(uow_factory=factory))})
    async with factory() as uow:
        account = await uow.accounts.create(
            consent=PrivacyNoticeReceipt.grant_current(),
            identities=(
                AccountIdentity.discord(999),
                AccountIdentity.discord(1000),
                # Java cannot sign in, so it does not count toward keeping the last Discord identity.
                AccountIdentity.java(UUID("069a79f4-44e9-4726-a5be-fca90e38aaf5")),
            ),
        )
        identity_id = account.identities[0].id
        assert identity_id is not None
        await uow.accounts.upsert_profile(account.id, ProfileUpdate(bio="Keep", avatar_identity_id=identity_id))
        await uow.commit()
    actor = UserActor(account_id=account.id)
    result = await executor.execute(
        EditCommand(
            UNLINK_EDIT,
            (Revision(account_target(account.id), account.revision),),
            EditValues.of({"identity_id": identity_id}),
        ),
        context=ActingContext.direct(actor),
    )
    assert result.receipt is not None
    assert result.receipt.final
    async with factory() as uow:
        profile = await uow.accounts.get_profile(account.id)
        assert profile is not None
        assert profile.bio == "Keep"
        assert profile.avatar_identity_id is None
    with pytest.raises(LastIdentityError):
        await executor.execute(
            EditCommand(
                UNLINK_EDIT, result.outcome.revisions, EditValues.of({"identity_id": account.identities[1].id})
            ),
            context=ActingContext.direct(actor),
        )


async def test_staff_clear_is_final_revision_checked_and_permanently_attributed(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, verification_code_pepper="test-pepper")
    permissions = AsyncMock(spec=PermissionService)
    permissions.require.return_value = None
    executor = EditExecutor(factory, {PROFILE_CLEAR: AccountProfileClear(permissions)})
    async with factory() as uow:
        account = await uow.accounts.create(
            consent=PrivacyNoticeReceipt.grant_current(), identities=(AccountIdentity.discord(991),)
        )
        staff = await uow.accounts.create(
            consent=PrivacyNoticeReceipt.grant_current(), identities=(AccountIdentity.discord(992),)
        )
        await uow.accounts.upsert_profile(account.id, ProfileUpdate(bio="remove me", hidden=True))
        await uow.commit()
    command = EditCommand(PROFILE_CLEAR, (Revision(account_target(account.id), account.revision),), EditValues.of({}))
    actor = UserActor(account_id=staff.id)
    result = await executor.execute(command, context=ActingContext.direct(actor))
    assert result.receipt is not None
    assert result.receipt.final
    with pytest.raises(RevisionConflictError):
        await executor.execute(
            EditCommand(PROFILE_CLEAR, command.expected, command.values), context=ActingContext.direct(actor)
        )
    await executor.execute(command, context=ActingContext.direct(actor))
    permissions.require.side_effect = AuthorizationError
    with pytest.raises(AuthorizationError):
        await executor.execute(
            EditCommand(PROFILE_CLEAR, result.outcome.revisions, command.values), context=ActingContext.direct(actor)
        )
    async with factory() as uow:
        profile = await uow.accounts.get_profile(account.id)
        assert profile is not None
        assert profile.bio is None
        assert not profile.hidden
    async with migrated_session_factory() as session:
        entries = list(await session.scalars(select(ProfileClearAudit)))
    assert len(entries) == 1
    assert entries[0].actor_account_id == actor.account_id
    assert entries[0].account_id == account.id
    assert entries[0].revision == result.outcome.revisions[0].value
