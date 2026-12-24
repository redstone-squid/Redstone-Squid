"""Browser sessions as their owner lists and signs them out."""

from functools import partial

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.auth.application.web import WebSessionService
from squid.core.auth.models.sessions import WebSession
from squid.core.errors import AuthorizationError, NotFoundError
from tests.support.database import TEST_WORKER, acting_as

FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)


class Clock:
    def __init__(self) -> None:
        self.now = Instant.now()

    def __call__(self) -> Instant:
        return self.now


def browser(account_id: int, session_id: str) -> ActingContext:
    return ActingContext.direct(UserActor(account_id=account_id, credential_id=f"browser:{session_id}"))


async def test_owner_lists_and_signs_out_only_their_own_sessions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    clock = Clock()
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    def service(context: ActingContext) -> WebSessionService:
        return WebSessionService({}, 336, "pepper", now=clock, uow_factory=acting_as(factory, context))

    async with migrated_session_factory.begin() as session:
        owner, other = Account(), Account()
        session.add_all([owner, other])
        await session.flush()
        expires = clock.now.add(hours=1)
        current = WebSession(token_hash=b"a", account_id=owner.id, expires_at=expires, user_agent=FIREFOX)
        phone = WebSession(token_hash=b"b", account_id=owner.id, expires_at=expires, user_agent=IPHONE)
        stranger = WebSession(token_hash=b"c", account_id=other.id, expires_at=expires, user_agent=None)
        session.add_all([current, phone, stranger])
    context = browser(owner.id, str(current.id))

    listed = {row.id: row for row in await service(context).list_sessions()}

    assert set(listed) == {current.id, phone.id}
    assert (listed[current.id].current, listed[current.id].browser, listed[current.id].platform) == (
        True,
        "Firefox",
        "Linux",
    )
    assert (listed[phone.id].current, listed[phone.id].browser, listed[phone.id].platform) == (False, "Safari", "iOS")
    with pytest.raises(NotFoundError):
        await service(context).revoke_session(stranger.id)
    with pytest.raises(AuthorizationError):
        await service(ActingContext.direct(UserActor(account_id=owner.id))).list_sessions()

    assert await service(context).revoke_other_sessions() == 1
    assert [row.id for row in await service(context).list_sessions()] == [current.id]
    await service(context).revoke_session(current.id)
    assert await service(context).list_sessions() == ()
    async with factory() as uow:
        assert await uow.web_sessions.delete_ended(clock.now.add(seconds=1)) == 2


async def test_last_seen_is_written_at_most_once_a_minute(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    clock = Clock()
    service = WebSessionService(
        {}, 336, "pepper", now=clock, uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    )
    token = "browser-token"
    async with migrated_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        signed_in = WebSession(
            token_hash=service.hash_token(token),
            account_id=account.id,
            expires_at=clock.now.add(hours=1),
            last_seen_at=clock.now,
        )
        session.add(signed_in)

    async def last_seen() -> Instant:
        async with migrated_session_factory() as session:
            value = await session.scalar(select(WebSession.last_seen_at).where(WebSession.id == signed_in.id))
            assert value is not None
            return value

    first = await last_seen()
    clock.now = first.add(seconds=30)
    assert await service.authenticate(token) is not None
    assert await last_seen() == first
    clock.now = first.add(seconds=90)
    assert await service.authenticate(token) is not None
    assert await last_seen() == clock.now
