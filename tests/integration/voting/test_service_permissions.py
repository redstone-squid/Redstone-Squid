"""Poll mutations read current account grants inside their writing transaction."""

from dataclasses import replace
from functools import partial

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor, UserActor
from squid.core.errors import AuthorizationError
from squid.core.permissions.models import PermissionGrant
from squid.core.sync.models import DiscordSyncQueueItem
from squid.core.voting.application import VoteService
from squid.core.voting.domain import PollScope, VoteRejection, VoteStatus, VoteVisibility
from tests.support.database import TEST_WORKER
from tests.support.voting import generic_menu


async def test_polls_recheck_grants_and_queue_their_result_once_closed(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service = partial(VoteService, uow_factory=partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER))
    async with sessions.begin() as session:
        creator, moderator = Account(), Account()
        session.add_all([creator, moderator])
        await session.flush()
        session.add(PermissionGrant(pattern="vote.poll.create", effect=1, subject_account_id=creator.id))
        session.add(PermissionGrant(pattern="vote.poll.close_any", effect=1, subject_account_id=moderator.id))
    operator = UserActor(account_id=creator.id, guild_id=10, capabilities=frozenset({"vote.network.create"}))

    async def create(actor: UserActor, scope: PollScope) -> int:
        return await service(actor=actor).create_generic_poll(
            question="Ready?",
            visibility=VoteVisibility.VISIBLE_LIVE,
            duration_seconds=3600,
            guild_id=10 if scope is PollScope.GUILD else None,
            scope=scope,
            menu=generic_menu(None),
        )

    with pytest.raises(AuthorizationError):
        await create(operator, PollScope.NETWORK)
    with pytest.raises(AuthorizationError):
        await create(replace(operator, credential_scopes=frozenset({"vote.poll.cast"})), PollScope.GUILD)
    session_id = await create(operator, PollScope.GUILD)
    # Anyone may list network polls, but a server poll's channel may be private.
    assert (await service(actor=AnonymousActor()).list_network_polls()).total == 0
    reviewer = UserActor(account_id=moderator.id, guild_id=10, capabilities=frozenset({"vote.poll.close_any"}))
    async with sessions.begin() as session:
        await session.execute(delete(PermissionGrant).where(PermissionGrant.subject_account_id == moderator.id))
    refusal = await service(actor=reviewer).close(session_id)
    assert refusal.rejection is VoteRejection.NOT_AUTHORIZED
    assert refusal.session is not None
    assert refusal.session.status is VoteStatus.OPEN
    posted = refusal.session
    assert (await service(actor=reviewer).cancel_poll(posted)).rejection is VoteRejection.NOT_AUTHORIZED

    author = service(actor=replace(operator, capabilities=frozenset()))
    edited = (
        await author.edit_poll(posted, question="Ready?", description="For Saturday", duration_seconds=7200)
    ).session
    assert edited is not None
    assert posted.poll is not None
    assert edited.poll is not None
    assert edited.poll.description == "For Saturday"
    assert edited.poll.edited_at is not None
    assert edited.poll.deadline > posted.poll.deadline
    # The author last saw the poll without its description.
    assert (await author.cancel_poll(posted)).rejection is VoteRejection.CLOSED
    unwanted = await author.get_session(await create(operator, PollScope.GUILD))
    assert unwanted is not None
    cancelled = (await author.cancel_poll(unwanted)).session
    assert cancelled is not None
    assert cancelled.status is VoteStatus.VOID

    result_jobs = select(DiscordSyncQueueItem.source_key).where(DiscordSyncQueueItem.resource_kind == "poll_result")
    async with sessions() as session:
        assert (await session.scalars(result_jobs)).all() == []
    assert (await author.close(session_id)).just_closed
    async with sessions() as session:
        assert (await session.scalars(result_jobs)).all() == [str(session_id)]
