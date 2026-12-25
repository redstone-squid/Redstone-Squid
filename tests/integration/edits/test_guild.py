"""Guild scalar and child edits use the same optimistic boundary."""

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import AnonymousActor, UserActor
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision, RevisionConflictError
from squid.core.errors import AuthorizationError
from squid.core.permissions.application.services import PermissionService
from squid.core.settings.application.edits import GUILD_EDIT, GuildSettingsEdit
from squid.core.settings.application.services import SettingsService
from squid.core.voting.domain import RoleWeight, VoteKind
from squid.core.voting.domain.models import VoteConfiguration
from tests.support.database import TEST_WORKER, edit_executor

GUILD = 70001


async def test_guild_child_writes_advance_root_and_block_stale_undo(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    settings = SettingsService(
        uow_factory=factory,
        permissions=PermissionService(uow_factory=factory),
        actor=AnonymousActor(),
    )
    executor = edit_executor(factory, {GUILD_EDIT: GuildSettingsEdit(PermissionService(uow_factory=factory))})
    actor = UserActor(account_id=None, guild_id=GUILD, is_bot_owner=True, discord_user_id=17)
    _, revision = await settings.guild_snapshot(GUILD)
    saved = await executor(actor=actor).execute(
        EditCommand(
            GUILD_EDIT, (Revision(EditTarget.guild_settings(GUILD), revision),), EditValues.of({"locale": "zh-CN"})
        )
    )
    assert saved.receipt is not None
    async with factory() as uow:
        await uow.votes.set_role_weight(RoleWeight(GUILD, VoteKind.BUILD, 99, 2))
        await uow.commit()
    snapshot, current = await settings.guild_snapshot(GUILD)
    assert current > saved.outcome.revisions[0].value
    assert snapshot.voting[VoteKind.BUILD].weights == (RoleWeight(GUILD, VoteKind.BUILD, 99, 2),)
    with pytest.raises(RevisionConflictError):
        await executor(actor=actor).execute(saved.receipt.undo(saved.outcome.revisions))
    # Returning to the old value does not return to the old version (the ABA case).
    for locale in (None, "zh-CN"):
        async with factory() as uow:
            row = await uow.settings.get_or_create_for_update(GUILD)
            row.locale = locale
            await uow.commit()
    with pytest.raises(RevisionConflictError):
        await executor(actor=actor).execute(saved.receipt.undo(saved.outcome.revisions))


async def test_guild_voting_round_trip_and_current_authority(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    settings = SettingsService(
        uow_factory=factory,
        permissions=PermissionService(uow_factory=factory),
        actor=AnonymousActor(),
    )
    executor = edit_executor(factory, {GUILD_EDIT: GuildSettingsEdit(PermissionService(uow_factory=factory))})
    actor = UserActor(guild_id=GUILD, is_bot_owner=True, discord_user_id=17)
    snapshot, revision = await settings.guild_snapshot(GUILD)
    voting = snapshot.voting | {VoteKind.BUILD: VoteConfiguration(None, (RoleWeight(GUILD, VoteKind.BUILD, 99, 2),))}
    replacement = snapshot.model_copy(update={"voting": voting})
    saved = await executor(actor=actor).execute(
        EditCommand(
            GUILD_EDIT,
            (Revision(EditTarget.guild_settings(GUILD), revision),),
            EditValues.of({"voting": replacement.model_dump(mode="json")["voting"]}),
        )
    )
    assert saved.receipt is not None
    revoked = UserActor(guild_id=GUILD, discord_user_id=17)
    with pytest.raises(AuthorizationError):
        await executor(actor=revoked).execute(saved.receipt.undo(saved.outcome.revisions))
    undone = await executor(actor=actor).execute(saved.receipt.undo(saved.outcome.revisions))
    assert undone.outcome.revisions[0].value > saved.outcome.revisions[0].value
    assert (await settings.guild_snapshot(GUILD))[0].voting[VoteKind.BUILD].weights == ()
