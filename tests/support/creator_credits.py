"""Published build credits for attribution integration tests."""

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.models import Account
from squid.core.actors import UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import BuildCredit, OtherBuild
from squid.core.creators.application.ports import CreatorUnitOfWork
from squid.core.creators.application.services import CreatorService
from squid.core.creators.domain.names import fold_creator_name
from squid.core.creators.domain.suggestions import SuggestionDecision
from squid.core.creators.models import Creator, CreditedNameEntry
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.build_edits import build_edit_session


async def creator_of(session: AsyncSession, account_id: int) -> Creator:
    """The account's creator, added first when the test stored only the account."""
    creator = await session.scalar(select(Creator).where(Creator.account_id == account_id))
    if creator is None:
        creator = Creator.for_account(await session.get_one(Account, account_id))
        session.add(creator)
        await session.flush()
    return creator


async def publish_credits(
    sessions: async_sessionmaker[AsyncSession], names: Sequence[str], *, owner: int | None = None
) -> list[BuildCredit]:
    async with build_edit_session(sessions) as session:
        submitter = Account()
        session.add(submitter)
        await session.flush()
        build = OtherBuild(
            submission_status=BuildStatus.APPROVED, submitter_account_id=submitter.id, ai_generated=False
        )
        keys = [fold_creator_name(name) for name in names]
        aliases = {
            alias.normalized_name: alias
            for alias in await session.scalars(
                select(CreditedNameEntry).where(CreditedNameEntry.normalized_name.in_(keys))
            )
        }
        for name, key in zip(names, keys, strict=True):
            if key not in aliases:
                aliases[key] = CreditedNameEntry(name=name)
                session.add(aliases[key])
        await session.flush()
        creator_id = None if owner is None else (await creator_of(session, owner)).id
        build.build_credits = [
            BuildCredit(position=i, name=name.strip(), name_id=aliases[key].id, creator_id=creator_id)
            for i, (name, key) in enumerate(zip(names, keys, strict=True))
        ]
        session.add(build)
        await session.flush()
        return list(build.build_credits)


def creator_service(factory: UnitOfWorkFactory[CreatorUnitOfWork], account_id: int) -> CreatorService:
    """The creator service as used by an account that may do anything."""
    return CreatorService(uow_factory=factory, actor=UserActor(account_id=account_id, is_bot_owner=True))


async def claim_credits(factory: UnitOfWorkFactory[CreatorUnitOfWork], account_id: int, name: str) -> None:
    """Claim every credit under a name and approve the claim."""
    creators = creator_service(factory, account_id)
    review = await creators.claim_name(name)
    chosen = SuggestionDecision(credit_ids=[credit.credit_id for credit in review.credits])
    await creators.approve(review.suggestion.id, chosen)
