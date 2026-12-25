"""Read guild roles and bans over Discord's REST API, which needs neither a gateway nor member events.

Build votes and permission explanations use it for an account's roles, and worker recounts
for the roles a reacting user voted with.
"""

import enum
import logging
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any, Literal, Protocol

import aiohttp
import discord
from discord.errors import DiscordException, Forbidden, NotFound

from squid.core.accounts.application.ports import AccountUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import UserActor
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.domain import GuildMember, Voter, VoteRejection
from squid.discord_rest import UNKNOWN_BAN_ERROR_CODE, UNKNOWN_MEMBER_ERROR_CODE, DiscordRestClosedError

logger = logging.getLogger(__name__)


class DiscordIdLookup(Protocol):
    """The account-to-snowflake read this adapter needs to reach Discord at all."""

    async def discord_ids_for(self, account_id: int) -> tuple[int, ...]: ...


class AccountDiscordIds:
    """Find an account's Discord user IDs, oldest link first."""

    def __init__(self, uow_factory: UnitOfWorkFactory[AccountUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def discord_ids_for(self, account_id: int) -> tuple[int, ...]:
        async with self._uow_factory() as uow:
            account = await uow.accounts.get(account_id)
        if account is None:
            return ()
        return tuple(
            identity.discord_id
            for identity in account.identities_for(IdentityProvider.DISCORD)
            if identity.discord_id is not None
        )


class _NotAMember(enum.Enum):
    """Why a member lookup produced no actor."""

    ABSENT = enum.auto()
    """Discord says this user is not in the guild."""
    UNKNOWN = enum.auto()
    """The bot cannot read the guild, so membership is unproven either way."""


type _Membership = GuildMember | _NotAMember


class DiscordRestGuildMembers:
    """Look up an account's roles in a guild over Discord's REST API.

    The account supplies a Discord identity; a member lookup supplies its guild
    roles, and the guild its owner and which roles manage it. Answers are cached for
    `cache_ttl_seconds`, including confirmed absences. A denied lookup is retried on the
    next request.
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
        self._managers: dict[int, tuple[float, int, frozenset[int]]] = {}
        """Each guild's owner and the roles that grant Manage Server, with when they expire."""
        self._bans: dict[tuple[int, int], tuple[float, bool]] = {}
        self._unreadable_bans: dict[int, float] = {}
        """Guilds that refuse to show the bot their bans, with when to ask again."""

    async def actor(self, account_id: int, guild_id: int) -> UserActor | None:
        """Return cached or fetched membership facts for an interactive request.

        Missing identities, absent members, and unreadable guilds return None. Other
        lookup failures raise `DiscordMemberServiceUnavailableError`. The actor never
        carries Manage Server, so the shortcut it grants is not applied here.
        """
        discord_ids = await self._account_discord_ids(account_id)
        member = await self._membership(discord_ids[0], guild_id) if discord_ids else None
        if not isinstance(member, GuildMember):
            return None
        return UserActor(
            account_id=account_id,
            discord_user_id=member.discord_user_id,
            guild_id=guild_id,
            discord_role_ids=member.role_ids,
        )

    async def voter_member(
        self, guild_id: int, voter: Voter, *, fresh: bool = False
    ) -> GuildMember | Literal[VoteRejection.BANNED] | None:
        """Return a voter's member in a guild, or whether the guild bans them, asking Discord again if `fresh`.

        An account's first Discord identity supplies the member. Bans are looked up only when
        that finds none, for every identity, so a second linked user does not get around one.
        Missing identities, and guilds whose members or bans the bot may not read, return None.
        Other lookup failures raise `DiscordMemberServiceUnavailableError`.
        """
        if voter.discord_user_id is not None:
            discord_ids: tuple[int, ...] = (voter.discord_user_id,)
        else:
            assert voter.account_id is not None
            discord_ids = await self._account_discord_ids(voter.account_id)
        if not discord_ids:
            return None
        membership = await self._membership(discord_ids[0], guild_id, fresh=fresh)
        if isinstance(membership, GuildMember):
            return membership
        for discord_id in discord_ids:
            if await self._is_banned(discord_id, guild_id, fresh=fresh):
                return VoteRejection.BANNED
        return None

    async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
        """Return a Discord user's roles in a guild, or None when they are not a member.

        Unreadable guilds and other lookup failures raise `DiscordMemberServiceUnavailableError`.
        """
        membership = await self._membership(discord_user_id, guild_id)
        if membership is _NotAMember.UNKNOWN:
            msg = "Discord did not allow the bot to read this guild member."
            raise DiscordMemberServiceUnavailableError(msg, context={"guild_id": guild_id})
        return membership if isinstance(membership, GuildMember) else None

    async def _account_discord_ids(self, account_id: int) -> tuple[int, ...]:
        return () if self._discord_ids is None else await self._discord_ids.discord_ids_for(account_id)

    async def _is_banned(self, discord_id: int, guild_id: int, *, fresh: bool) -> bool:
        """Return whether a guild bans a user, or False while the bot may not read its bans.

        Refusing every non-member would be worse than missing a ban, so a refused lookup is
        logged once, not for each vote, and the guild is not asked again until the cache
        time has passed. That way a newly granted permission takes effect without a restart.
        """
        now = self._clock()
        if self._unreadable_bans.get(guild_id, now) > now:
            return False
        cached = self._bans.get((guild_id, discord_id))
        if not fresh and cached is not None and cached[0] > now:
            return cached[1]
        try:
            await self._request(self._client.http.get_ban(discord_id, guild_id), guild_id)
            banned = True
        except (NotFound, Forbidden) as error:
            if error.code != UNKNOWN_BAN_ERROR_CODE:
                if guild_id not in self._unreadable_bans:
                    logger.exception(
                        "Cannot check bans in Discord server %s, so people banned there can still vote. "
                        "Give the bot the Ban Members permission in that server.",
                        guild_id,
                        extra={"squid.discord.guild_id": guild_id},
                    )
                self._unreadable_bans[guild_id] = now + self._cache_ttl_seconds
                return False
            banned = False
        self._unreadable_bans.pop(guild_id, None)
        self._bans[guild_id, discord_id] = (now + self._cache_ttl_seconds, banned)
        return banned

    async def _membership(self, discord_id: int, guild_id: int, *, fresh: bool = False) -> _Membership:
        """Return the cached lookup for this guild member, or fetch and cache a fresh one."""
        cache_key = (guild_id, discord_id)
        now = self._clock()
        cached = self._cache.get(cache_key)
        if not fresh and cached is not None and cached[0] > now:
            return cached[1]
        membership = await self._fetch_membership(discord_id, guild_id)
        if membership is _NotAMember.UNKNOWN:
            self._cache.pop(cache_key, None)
        else:
            self._cache[cache_key] = (now + self._cache_ttl_seconds, membership)
        return membership

    async def _fetch_membership(self, discord_id: int, guild_id: int) -> _Membership:
        """Read one member, whose roles alone do not show whether they manage the guild.

        The raw payloads are enough: parsing a Member would need a Guild object, which a
        gateway-less client does not have.
        """
        try:
            payload = await self._request(self._client.http.get_member(guild_id, discord_id), guild_id)
            owner_id, manager_roles = await self._guild_managers(guild_id)
        except NotFound as error:
            return _NotAMember.ABSENT if error.code == UNKNOWN_MEMBER_ERROR_CODE else _NotAMember.UNKNOWN
        except Forbidden:
            return _NotAMember.UNKNOWN
        try:
            role_ids = frozenset(int(role_id) for role_id in payload["roles"])
        except (KeyError, TypeError, ValueError) as error:
            raise self._malformed(guild_id) from error
        # Every member has the @everyone role, whose ID is the guild's and which payloads leave out.
        manages = discord_id == owner_id or not manager_roles.isdisjoint({*role_ids, guild_id})
        return GuildMember(discord_id, role_ids, manages)

    async def _guild_managers(self, guild_id: int) -> tuple[int, frozenset[int]]:
        """Return the guild's owner and the roles with Administrator or Manage Server."""
        now = self._clock()
        cached = self._managers.get(guild_id)
        if cached is not None and cached[0] > now:
            return cached[1:]
        payload = await self._request(self._client.http.get_guild(guild_id, with_counts=False), guild_id)
        try:
            owner_id = int(payload["owner_id"])
            roles = frozenset(
                int(role["id"])
                for role in payload["roles"]
                if (permissions := discord.Permissions(int(role["permissions"]))).administrator
                or permissions.manage_guild
            )
        except (KeyError, TypeError, ValueError) as error:
            raise self._malformed(guild_id) from error
        self._managers[guild_id] = (now + self._cache_ttl_seconds, owner_id, roles)
        return owner_id, roles

    @staticmethod
    async def _request(request: Awaitable[Any], guild_id: int) -> Any:
        """Await a Discord request, leaving only a refusal or a missing guild or member as Discord's own error."""
        try:
            return await request
        except NotFound, Forbidden:
            raise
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

    @staticmethod
    def _malformed(guild_id: int) -> DiscordMemberServiceUnavailableError:
        msg = "Discord returned malformed guild membership information."
        return DiscordMemberServiceUnavailableError(msg, context={"guild_id": guild_id})
