"""Tag library edits: alias, proposal, and moderation history against current authority."""

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.builds.history import HistoryActor
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import EditCommand, EditTarget, Revision, RevisionConflictError
from squid.core.errors import AuthorizationError, ConflictError, InvalidStateError
from squid.core.permissions.application.services import PermissionService
from squid.core.tags.application import TagService
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    AliasValues,
    ModerationValues,
    ProposalValues,
    TagAliasEdit,
    TagModerationEdit,
    TagProposalEdit,
)
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAlias, TagDefinition
from tests.support.database import TEST_WORKER, acting_as, edit_executor


async def test_alias_history_fences_later_edits_and_current_permissions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    async with sessions.begin() as session:
        definition = TagDefinition(
            stable_key="test_restriction",
            display_name="Restriction",
            normalized_name="restriction",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="miscellaneous",
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        session.add(definition)
    permissions = PermissionService(uow_factory=factory)
    executor = edit_executor(factory, {ALIAS_EDIT: TagAliasEdit(permissions)})
    actor = UserActor(discord_user_id=1, is_bot_owner=True)
    command = EditCommand(
        ALIAS_EDIT,
        (Revision(EditTarget.tag(definition.id), definition.revision),),
        AliasValues(alias="Alternate").edit_values(),
    )
    saved = await executor(actor=actor).execute(command)
    assert saved.receipt is not None
    assert (await executor(actor=actor).execute(command)).replayed
    with pytest.raises(AuthorizationError):
        await executor(actor=UserActor(discord_user_id=2)).execute(saved.receipt.undo(saved.outcome.revisions))
    undone = await executor(actor=actor).execute(saved.receipt.undo(saved.outcome.revisions))
    assert undone.receipt is not None
    async with factory() as uow:
        assert not await uow.restrictions.has_alias(definition.id, "Alternate")
    redone = await executor(actor=actor).execute(saved.receipt.redo(undone.outcome.revisions))
    assert redone.receipt is not None
    await executor(actor=actor).execute(
        EditCommand(ALIAS_EDIT, redone.outcome.revisions, AliasValues(alias="Other alias").edit_values())
    )
    tags = TagService(uow_factory=factory)
    context = ActingContext.direct(AnonymousActor())
    detail = await tags.public_definition(definition.id)
    assert detail is not None
    assert detail.alias_names == ["Alternate", "Other alias"]
    assert detail.build_count == 0
    for prefix in ("ReSt", "aLt", " other  A "):
        matches = await tags.public_definitions(
            kind=TagSemanticKind.RESTRICTION, authority=TagAuthority.OFFICIAL, q=prefix
        )
        assert [tag.id for tag in matches] == [definition.id]
    for prefix in ("ternate", "%", "_"):
        assert not await tags.public_definitions(q=prefix)
    assert not await tags.public_definitions(kind=TagSemanticKind.PATTERN, q="alternate")
    assert not await tags.public_definitions(authority=TagAuthority.USER, q="alternate")
    with pytest.raises(RevisionConflictError):
        await executor(actor=actor).execute(redone.receipt.undo(redone.outcome.revisions))


async def test_proposals_keep_identity_through_undo_and_moderation_is_final(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        account = await uow.accounts.create(consent=PrivacyNoticeReceipt.grant_current())
        await uow.commit()
    tags = TagService(uow_factory=factory)
    identity = await tags.reserve_identity()
    executor = edit_executor(
        factory,
        {
            PROPOSAL_EDIT: TagProposalEdit(),
            MODERATION_EDIT: TagModerationEdit(PermissionService(uow_factory=factory)),
        },
    )
    actor = UserActor(account_id=account.id)
    values = ProposalValues(display_name=" Compact ", value_type=TagValueType.NONE, query_name="compact")
    command = EditCommand(PROPOSAL_EDIT, (Revision(EditTarget.tag(identity), 0),), values.edit_values())
    created = await executor(actor=actor).execute(command)
    assert created.receipt is not None
    assert [row.id for row in await tags.pending()] == [identity]
    assert await tags.public_definition(identity) is None
    with pytest.raises(ConflictError):
        await executor(actor=actor).execute(
            EditCommand(
                PROPOSAL_EDIT,
                (Revision(EditTarget.tag(await tags.reserve_identity()), 0),),
                values.edit_values(),
            )
        )
    undone = await executor(actor=actor).execute(created.receipt.undo(created.outcome.revisions))
    assert undone.receipt is not None
    assert await tags.pending() == ()
    assert (await executor(actor=actor).execute(command)).replayed
    assert await tags.pending() == ()
    # A withdrawn proposal gives its query name up until it is restored.
    async with factory() as uow:
        assert await uow.tags.query_name_available("compact", 0)
    redone = await executor(actor=actor).execute(created.receipt.redo(undone.outcome.revisions))
    assert redone.receipt is not None
    (restored,) = await tags.pending()
    assert restored.id == identity
    assert restored.stable_key == values.stable_key
    moderation = EditCommand(
        MODERATION_EDIT,
        redone.outcome.revisions,
        ModerationValues(status=TagModerationStatus.APPROVED).edit_values(),
    )
    with pytest.raises(AuthorizationError):
        await executor(actor=actor).execute(moderation)
    approved = await executor(actor=UserActor(account_id=account.id, is_bot_owner=True)).execute(moderation)
    assert approved.receipt is not None
    assert approved.receipt.final
    (proposal,) = await tags.list_proposals(TagModerationStatus.APPROVED)
    assert proposal.definition.id == identity
    assert proposal.proposer == HistoryActor(None, account.public_account_id)
    with pytest.raises(ConflictError):
        await executor(actor=UserActor(account_id=account.id, is_bot_owner=True)).execute(
            EditCommand(
                MODERATION_EDIT,
                approved.outcome.revisions,
                ModerationValues(status=TagModerationStatus.REJECTED).edit_values(),
            )
        )

    with pytest.raises(InvalidStateError):
        approved.receipt.undo(approved.outcome.revisions)
    assert [row.id for row in await tags.public_definitions()] == [identity]
    assert await tags.public_definition(identity) is not None
    with pytest.raises(ConflictError):
        await executor(actor=actor).execute(redone.receipt.undo(approved.outcome.revisions))


async def test_proposal_undo_refuses_a_definition_already_in_use(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        account = await uow.accounts.create(consent=PrivacyNoticeReceipt.grant_current())
        await uow.commit()
    tags = TagService(uow_factory=factory)
    identity = await tags.reserve_identity()
    actor = UserActor(account_id=account.id)
    executor = EditExecutor(acting_as(factory, ActingContext.direct(actor)), {PROPOSAL_EDIT: TagProposalEdit()})
    result = await executor.execute(
        EditCommand(
            PROPOSAL_EDIT,
            (Revision(EditTarget.tag(identity), 0),),
            ProposalValues(display_name="Used proposal", value_type=TagValueType.NONE).edit_values(),
        )
    )
    assert result.receipt is not None
    async with migrated_session_factory.begin() as session:
        definition = await session.get(TagDefinition, identity)
        assert definition is not None
        session.add(TagAlias(definition=definition, alias="Referenced", normalized_alias="referenced"))
    with pytest.raises(ConflictError):
        await executor.execute(result.receipt.undo(result.outcome.revisions))
