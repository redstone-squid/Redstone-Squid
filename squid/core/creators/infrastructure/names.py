"""Load what to call people, for every screen that names those behind builds, votes and suggestions."""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.models import Account, AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.history import HistoryActor
from squid.core.builds.models import Build
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import account_name, creator_avatar_url
from squid.core.creators.infrastructure.attribution import attributed_credits, credit_creators
from squid.core.creators.models import Creator, CreatorHandle


@dataclass(frozen=True, slots=True)
class CreatorCard:
    """A creator as lists show them."""

    creator: Creator
    name: str | None
    avatar_url: str | None


async def creator_cards(
    session: AsyncSession, condition: ColumnElement[bool], *, private: bool = False
) -> dict[int, CreatorCard]:
    """Name the unmerged creators matching `condition` by `account_name`, each with their avatar.

    Public cards leave out hidden and proposed creators, and ignore Discord usernames, private identities,
    staff-only handles and the credits they attribute. `private` uses everything, for the person themselves
    and for moderators.
    """
    query = select(Creator).where(condition, Creator.merged_into_id.is_(None))
    if not private:
        query = query.where(~Creator.hidden, ~Creator.provisional)
    creators = {creator.id: creator for creator in await session.scalars(query)}
    if not creators:
        return {}
    unnamed = [creator.id for creator in creators.values() if not creator.display_name]
    aliases: defaultdict[int, list[CreditedNameCount]] = defaultdict(list)
    if unnamed:
        credits = credit_creators() if private else attributed_credits()
        rows = await session.execute(
            select(credits.c.creator_id, credits.c.name, func.count(func.distinct(credits.c.build_id)))
            .join(Build, Build.id == credits.c.build_id)
            .where(credits.c.creator_id.in_(unnamed), Build.submission_status == BuildStatus.APPROVED)
            .group_by(credits.c.creator_id, credits.c.name)
        )
        for creator_id, name, count in rows:
            aliases[creator_id].append(CreditedNameCount(name, count))
    identities: defaultdict[int, list[AccountIdentity]] = defaultdict(list)
    accounts = {creator.account_id: creator.id for creator in creators.values() if creator.account_id is not None}
    if accounts:
        linked = select(AccountIdentity).where(AccountIdentity.account_id.in_(accounts)).order_by(AccountIdentity.id)
        for identity in await session.scalars(linked if private else linked.where(AccountIdentity.is_public)):
            identities[accounts[identity.account_id]].append(identity)
    handles: defaultdict[int, list[CreatorHandle]] = defaultdict(list)
    holder = func.coalesce(Creator.canonical_id, Creator.id)
    found = (
        select(holder, CreatorHandle)
        .join(Creator, Creator.id == CreatorHandle.creator_id)
        .where(Creator.id.in_(creators) | Creator.canonical_id.in_(creators))
        .order_by(CreatorHandle.position, CreatorHandle.id)
    )
    for creator_id, handle in await session.execute(found if private else found.where(CreatorHandle.is_public)):
        handles[creator_id].append(handle)
    return {
        creator.id: CreatorCard(
            creator,
            account_name(
                creator.display_name,
                aliases[creator.id],
                (
                    *(
                        (Platform(row.provider), name)
                        for row in identities[creator.id]
                        if (name := row.private_name if private else row.display_name)
                    ),
                    *((row.platform, name) for row in handles[creator.id] if (name := row.username)),
                ),
            ),
            creator_avatar_url(creator, identities[creator.id], handles[creator.id]),
        )
        for creator in creators.values()
    }


async def account_names(
    session: AsyncSession, account_ids: Collection[int], *, private: bool = False
) -> dict[int, str]:
    """Name each account as `creator_cards` does, leaving out those with nothing to show. Deleted accounts have no name."""
    if not account_ids:
        return {}
    cards = await creator_cards(session, Creator.account_id.in_(account_ids), private=private)
    return {
        card.creator.account_id: card.name
        for card in cards.values()
        if card.creator.account_id is not None and card.name is not None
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
