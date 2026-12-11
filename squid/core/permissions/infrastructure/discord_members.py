"""Read guild roles over Discord's REST API, for processes without a gateway.

Permission explanations use it for an account's roles, and worker recounts for the
roles a reacting user voted with.
"""

import enum
from collections.abc import Callable
from dataclasses import replace
from time import monotonic
from typing import Protocol

import aiohttp
import discord
from discord.errors import DiscordException, Forbidden, NotFound

from squid.core.accounts.application.ports import AccountUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import UserActor
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.domain import GuildMember
from squid.discord_rest import UNKNOWN_MEMBER_ERROR_CODE, DiscordRestClosedError


class DiscordIdLookup(Protocol):
    """The account-to-snowflake read this adapter needs to reach Discord at all."""

    async def discord_id_for(self, account_id: int) -> int | None: ...


class AccountDiscordIds:
    """Find an account's Discord user ID."""

    def __init__(self, uow_factory: UnitOfWorkFactory[AccountUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def discord_id_for(self, account_id: int) -> int | None:
        async with self._uow_factory() as uow:
            account = await uow.accounts.get(account_id)
        if account is None:
            return None
        identity = next(iter(account.identities_for(IdentityProvider.DISCORD)), None)
        return None if identity is None else identity.discord_id


class _NotAMember(enum.Enum):
    """Why a member lookup produced no actor."""

    ABSENT = enum.auto()
    """Discord says this user is not in the guild."""
    UNKNOWN = enum.auto()
    """The bot cannot read the guild, so membership is unproven either way."""


type _Membership = UserActor | _NotAMember


class DiscordRestGuildMembers:
    """Look up an account's roles in a guild over Discord's REST API.

    The account supplies a Discord identity; a member lookup supplies its guild
    roles. Lookups are cached per guild and Discord user for `cache_ttl_seconds`,
    including confirmed absences. A denied lookup is retried on the next request.
    """

    def __init__(
        self,
        client: discord.Client,
        *,
        discord_ids: DiscordIdLookup | None = None,
        cache_ttl_seconds: float = 300,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._client = client
        self._discord_ids = discord_ids
        self._cache_ttl_seconds = cache_ttl_seconds
        self._clock = clock
        self._cache: dict[tuple[int, int], tuple[float, _Membership]] = {}

    async def actor(self, account_id: int, guild_id: int) -> UserActor | None:
        """Return cached or fetched membership facts for an interactive request.

        Missing identities, absent members, and unreadable guilds return None. Other
        lookup failures raise `DiscordMemberServiceUnavailableError`.
        """
        discord_id = await self._discord_id(account_id)
        if discord_id is None:
            return None
        membership = await self._membership(account_id, discord_id, guild_id)
        return membership if isinstance(membership, UserActor) else None

    async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
        """Return a Discord user's roles in a guild, or None when they are not a member.

        The REST payload cannot show Manage Server, so `manage_server` is always
        false. Unreadable guilds and other lookup failures raise
        `DiscordMemberServiceUnavailableError`.
        """
        membership = await self._membership(None, discord_user_id, guild_id)
        if membership is _NotAMember.UNKNOWN:
            msg = "Discord did not allow the bot to read this guild member."
            raise DiscordMemberServiceUnavailableError(msg, context={"guild_id": guild_id})
        if membership is _NotAMember.ABSENT:
            return None
        return GuildMember(discord_user_id, membership.discord_role_ids)

    async def _discord_id(self, account_id: int) -> int | None:
        if self._discord_ids is None:
            return None
        return await self._discord_ids.discord_id_for(account_id)

    async def _membership(self, account_id: int | None, discord_id: int, guild_id: int) -> _Membership:
        """Return the cached lookup for this guild member, or fetch and cache a fresh one."""
        cache_key = (guild_id, discord_id)
        now = self._clock()
        cached = self._cache.get(cache_key)
        if cached is not None and cached[0] > now:
            membership = cached[1]
        else:
            membership = await self._fetch_membership(account_id, discord_id, guild_id)
            if membership is not _NotAMember.UNKNOWN:
                self._cache[cache_key] = (now + self._cache_ttl_seconds, membership)
        if not isinstance(membership, UserActor):
            return membership
        # Cache Discord facts, not account ownership: a merge can move an identity.
        return replace(membership, account_id=account_id)

    async def _fetch_membership(self, account_id: int | None, discord_id: int, guild_id: int) -> _Membership:
        try:
            # The raw payload is enough: only the role IDs matter, and parsing a Member
            # would need a Guild object, which a gateway-less client does not have.
            payload = await self._client.http.get_member(guild_id, discord_id)
        except NotFound as error:
            return _NotAMember.ABSENT if error.code == UNKNOWN_MEMBER_ERROR_CODE else _NotAMember.UNKNOWN
        except Forbidden:
            return _NotAMember.UNKNOWN
        except DiscordRestClosedError as error:
            msg = "The Discord member resolver is shut down."
            raise DiscordMemberServiceUnavailableError(msg, context={"guild_id": guild_id}) from error
        except (DiscordException, TimeoutError, aiohttp.ClientError, OSError) as error:
            # DiscordException covers RateLimited past the cap, 5xx, and a rejected login,
            # none of which let this lookup answer truthfully.
            msg = "Discord member lookup failed."
            raise DiscordMemberServiceUnavailableError(
                msg, context={"guild_id": guild_id, "error_type": type(error).__name__}
            ) from error
        return await self._actor_from_payload(payload, account_id, discord_id, guild_id)

    async def _actor_from_payload(
        self, payload: object, account_id: int | None, discord_id: int, guild_id: int
    ) -> UserActor:
        """Validate the member payload's roles.

        The member payload does not establish Manage Server or bot-owner status, so
        those permission shortcuts are not enabled here.
        """
        if not isinstance(payload, dict) or not isinstance(payload.get("roles"), list):
            raise self._malformed_member(guild_id)
        try:
            role_ids = frozenset(int(role_id) for role_id in payload["roles"])
        except (TypeError, ValueError) as error:
            raise self._malformed_member(guild_id) from error
        return UserActor(
            account_id=account_id, discord_user_id=discord_id, guild_id=guild_id, discord_role_ids=role_ids
        )

    @staticmethod
    def _malformed_member(guild_id: int) -> DiscordMemberServiceUnavailableError:
        msg = "Discord returned malformed guild membership information."
        return DiscordMemberServiceUnavailableError(msg, context={"guild_id": guild_id})
