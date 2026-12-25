"""Look up the Discord usernames that sign-in has not recorded."""

from typing import Protocol

from squid.core.accounts.application.ports import AccountUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import Actor
from squid.core.settings.application.discord import DiscordUnavailableError, DiscordUser
from squid.core.unit_of_work import UnitOfWorkFactory


class DiscordUsers(Protocol):
    async def user(self, user_id: int) -> DiscordUser | None: ...


async def fill_discord_usernames(
    uow_factory: UnitOfWorkFactory[AccountUnitOfWork], users: DiscordUsers | None, *, actor: Actor
) -> int:
    """Name linked Discord identities that have no username, and return how many were named.

    This covers accounts linked before usernames were stored and those the bot created. An
    outage ends the run; the next one continues with whatever is still missing.
    """
    actor.require_worker()
    if users is None:
        return 0
    async with uow_factory() as uow:
        missing = await uow.accounts.discord_ids_without_username()
    named = 0
    for discord_id in missing:
        try:
            user = await users.user(discord_id)
        except DiscordUnavailableError:
            break
        if user is None:
            continue
        async with uow_factory() as uow:
            await uow.accounts.record_username(IdentityProvider.DISCORD, str(discord_id), user.username)
            await uow.commit()
        named += 1
    return named
