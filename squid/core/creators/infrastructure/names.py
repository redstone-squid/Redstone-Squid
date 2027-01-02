"""Load what to call accounts, for every screen that names the people behind builds, votes and claims."""

from collections import defaultdict
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.domain.models import IdentityDetails
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.history import HistoryActor
from squid.core.builds.models import Build
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.profiles import account_name
from squid.core.creators.infrastructure.attribution import attributed_credits, credit_creators
from squid.core.creators.models import Creator


async def account_names(
    session: AsyncSession, account_ids: Collection[int], *, private: bool = False
) -> dict[int, str]:
    """Name each account by `account_name`, leaving out those with nothing to show.

    Public names leave out hidden profiles and ignore Discord usernames, private identities and
    the credits they attribute. `private` uses everything, for the account itself and for moderators. Deleted
    accounts never have a name.
    """
    if not account_ids:
        return {}
    accounts = (
        select(Account.id, Creator.display_name)
        .join(Creator, Creator.account_id == Account.id)
        .where(Account.id.in_(account_ids), Account.deleted_at.is_(None))
    )
    if not private:
        accounts = accounts.where(~Creator.hidden)
    display_names: dict[int, str | None] = {account_id: name for account_id, name in await session.execute(accounts)}
    unnamed = [account_id for account_id, name in display_names.items() if not name]
    aliases: defaultdict[int, list[CreditedNameCount]] = defaultdict(list)
    identities: defaultdict[int, list[IdentityDetails]] = defaultdict(list)
    if unnamed:
        credits = credit_creators() if private else attributed_credits()
        rows = await session.execute(
            select(credits.c.account_id, credits.c.name, func.count(func.distinct(credits.c.build_id)))
            .join(Build, Build.id == credits.c.build_id)
            .where(credits.c.account_id.in_(unnamed), Build.submission_status == BuildStatus.APPROVED)
            .group_by(credits.c.account_id, credits.c.name)
        )
        for account_id, name, count in rows:
            aliases[account_id].append(CreditedNameCount(name, count))
        named = select(AccountIdentity).where(
            AccountIdentity.account_id.in_(unnamed),
            func.coalesce(AccountIdentity.display_name, AccountIdentity.username).is_not(None)
            if private
            else AccountIdentity.is_public & AccountIdentity.display_name.is_not(None),
        )
        for identity in await session.scalars(named.order_by(AccountIdentity.id)):
            identities[identity.account_id].append(
                IdentityDetails(
                    identity.provider, identity.subject, identity.private_name if private else identity.display_name
                )
            )
    return {
        account_id: name
        for account_id, display_name in display_names.items()
        if (name := account_name(display_name, aliases[account_id], identities[account_id])) is not None
    }


async def history_actors(
    session: AsyncSession, account_ids: Collection[int], *, private: bool = False
) -> dict[int, HistoryActor]:
    """Each account as an actor, named as `account_names` would."""
    if not account_ids:
        return {}
    names = await account_names(session, account_ids, private=private)
    rows = await session.execute(select(Account.id, Account.public_account_id).where(Account.id.in_(account_ids)))
    return {account_id: HistoryActor(names.get(account_id), public_id) for account_id, public_id in rows}
