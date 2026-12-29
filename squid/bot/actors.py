"""Resolve Discord identities and membership into application actors."""

from collections import OrderedDict
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from uuid import UUID

import discord
from discord.ext.commands import Context
from whenever import Instant

from squid.core.accounts.application import AccountService
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.errors import AuthorizationError, InvalidStateError
from squid_ui.ext.discord import Deferral, Request

if TYPE_CHECKING:
    from squid.bot.app import RedstoneSquid

command_session: ContextVar[UUID | None] = ContextVar("command_session", default=None)
"""Session retained by screens opened through /impersonate run."""

_ACTOR_ATTRIBUTE = "_squid_actor"
"""Memo shared by a prefix command and its parent-group permission checks."""


class AccountIdCache:
    """Cache Discord-to-account lookups without creating accounts.

    Known accounts live for `ttl_seconds`; missing accounts use the shorter
    `miss_ttl_seconds` so new links become visible sooner. New entries evict the
    least recently used mapping when the cache is full. `forget` invalidates
    a known identity change immediately.
    """

    def __init__(self, *, ttl_seconds: float = 300, miss_ttl_seconds: float = 30, max_entries: int = 4096) -> None:
        self._entries: OrderedDict[int, tuple[int | None, Instant]] = OrderedDict()
        self._ttl_seconds = ttl_seconds
        self._miss_ttl_seconds = miss_ttl_seconds
        self._max_entries = max_entries

    async def resolve(self, accounts: Callable[[], AccountService], discord_id: int) -> int | None:
        """The account id behind a Discord id, or None when there is no account."""
        now = Instant.now()
        cached = self._entries.get(discord_id)
        if cached is not None and cached[1] > now:
            self._entries.move_to_end(discord_id)
            return cached[0]

        account_id = await accounts().account_id_for_identity(IdentityProvider.DISCORD, str(discord_id))
        ttl = self._ttl_seconds if account_id is not None else self._miss_ttl_seconds
        self._entries[discord_id] = (account_id, now.add(seconds=ttl))
        self._entries.move_to_end(discord_id)
        if len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return account_id

    def forget(self, discord_id: int) -> None:
        """Drop one entry, for when an account has just been linked."""
        self._entries.pop(discord_id, None)


def user_install_only(interaction: discord.Interaction[Any] | None) -> bool:
    """A guild in the payload can be partial, even with a synthetic bot member.

    A component clicker can differ from the installing user. In a server, rely
    on Discord's guild authorization for this interaction, not the clicker's ID.
    """
    if not isinstance(interaction, discord.Interaction):
        return False
    if interaction.guild_id is not None:
        return not interaction.is_guild_integration()
    return interaction.context.private_channel or interaction.is_user_integration()


def installation_audience(request: Request[Any, Any], options: Mapping[str, object]) -> Deferral:
    """Use a private reply for user-only installations or an explicit private request."""
    return "private" if options.get("private") or user_install_only(request.interaction) else "public"


def invocation_context() -> ActingContext:
    """The acting context Discord ingress bound for the invocation this task serves.

    Interactions, commands, routes and gateway events each bind one before any handler runs.
    """
    context = current_acting_context.get()
    if context is None:
        message = "No Discord invocation is bound to this task"
        raise InvalidStateError(message)
    return context


def has_manage_server(member: discord.Member) -> bool:
    """Return whether the member owns the guild or has Administrator or Manage Server."""
    permissions = member.guild_permissions
    return member.id == member.guild.owner_id or permissions.administrator or permissions.manage_guild


@asynccontextmanager
async def discord_interaction_scope(request: Request[Any, RedstoneSquid]) -> AsyncGenerator[None]:
    """Bind the caller's resolved actor while handling a command or mounted interaction and its result."""
    session = command_session.get()
    if session is None:
        context = ActingContext.direct(await request.client.actors.resolve(request))
    elif request.root is not None:
        context, member = await request.client.actors.command_context(request, session, "command:control")
        request.acting_user = member
    else:
        context = invocation_context()
        if context.session_id != session or context.operator.require_discord_user_id() != request.invoker.id:
            raise AuthorizationError
    with current_acting_context.set(context):
        yield


class DiscordActorResolver:
    """Build actors using one bot's account cache and application-owner rules."""

    def __init__(self, bot: RedstoneSquid) -> None:
        self._bot = bot

    async def bind_request_actor(
        self, request: Request[Any, RedstoneSquid], session_id: UUID | None, operation: str
    ) -> UserActor:
        """Resolve the workspace actor and bind it to the active Discord invocation."""
        context = await self.acting_context(request, session_id, operation)
        active = current_acting_context.get()
        if active is not None:
            # The ingress binding is restored when this callback ends.
            if (
                not isinstance(active.operator, UserActor)
                or active.operator.discord_user_id != context.operator.require_discord_user_id()
            ):
                raise AuthorizationError
            current_acting_context.set(replace(context, invocation_id=active.invocation_id))
        return context.effective.require_user()

    async def acting_context(
        self, request: Request[Any, RedstoneSquid], session_id: UUID | None, operation: str
    ) -> ActingContext:
        """Resolve a private workspace callback against the session it opened with."""
        if session_id is None:
            return await self._operator_context(request)
        context, _ = await self.command_context(request, session_id, operation)
        return context

    async def _operator_context(self, request: Request[Any, RedstoneSquid]) -> ActingContext:
        operator = await self.resolve(replace(request, acting_user=None), refresh=True)
        active = current_acting_context.get()
        if (
            active is not None
            and isinstance(active.operator, UserActor)
            and active.operator.discord_user_id == operator.discord_user_id
        ):
            return replace(active, operator=operator, effective=operator, session_id=None)
        return ActingContext.direct(operator)

    async def command_context(
        self, request: Request[Any, RedstoneSquid], session_id: UUID, operation: str
    ) -> tuple[ActingContext, discord.Member]:
        """Authenticate the native caller before lending the selected member's identity."""
        operator_context = await self._operator_context(request)
        operator = operator_context.operator.require_user()
        guild = request.guild
        channel = request.channel
        if (
            operator.guild_id is None
            or guild is None
            or not isinstance(channel, discord.abc.GuildChannel | discord.Thread)
        ):
            raise AuthorizationError
        resolved = await self._bot.open(operator_context).impersonation.use(
            f"discord:{guild.id}:{operator.discord_user_id}", session_id, operation
        )
        account = resolved.target
        if resolved.discord_id is None:
            raise AuthorizationError
        try:
            member = await guild.fetch_member(resolved.discord_id)
            permissions = channel.permissions_for(member)
            if not permissions.view_channel:
                raise AuthorizationError
            if isinstance(channel, discord.Thread) and channel.is_private() and not permissions.manage_threads:
                await channel.fetch_member(member.id)
        except (discord.NotFound, discord.Forbidden) as error:
            raise AuthorizationError from error
        effective = replace(await self.resolve(member, account_id=account.id), audit_use_id=resolved.use_id)
        return replace(operator_context, effective=effective, session_id=session_id), member

    def _accounts(self) -> AccountService:
        # Resolution runs before anyone is known to act, so it reads accounts as its own worker.
        return self._bot.open(ActingContext.worker("discord.actor-resolution")).accounts

    async def resolve(
        self,
        source: Request[Any, Any] | Context[Any] | discord.Member | discord.User,
        *,
        refresh: bool = False,
        account_id: int | None = None,
    ) -> UserActor:
        """Resolve a request, command context, already-fetched member, or user outside any guild.

        Normal checks use the supplied membership and cached account lookup.
        Command contexts also memoize the actor across their parent-group checks.
        With `refresh=True`, fetch current guild membership and bypass both
        caches. Discord failures propagate; a departed member is denied. Callers
        that already resolved the user's identity may supply its `account_id`.
        """
        if isinstance(source, discord.Member):
            user, guild = source, source.guild
            memoize = False
        elif isinstance(source, discord.User):
            user, guild = source, None
            memoize = False
        elif isinstance(source, Request):
            user, guild = source.user, source.guild
            active = current_acting_context.get()
            if source.acting_user is not None and active is not None and active.session_id is not None:
                effective = active.effective.require_user()
                if user.id != effective.discord_user_id or guild is None or guild.id != effective.guild_id:
                    raise AuthorizationError
                if not refresh and account_id is None:
                    return effective
            memoize = False
        else:
            user, guild = source.author, source.guild
            memoize = not refresh and account_id is None
            if memoize and isinstance(memoized := getattr(source, _ACTOR_ATTRIBUTE, None), UserActor):
                return memoized

        if isinstance(source, (Request, Context)) and user_install_only(source.interaction):
            guild = None
        member = user if isinstance(user, discord.Member) and guild is not None else None
        if guild is not None and member is not None and member.guild.id != guild.id:
            raise AuthorizationError
        if refresh:
            member = None
            if guild is not None:
                try:
                    member = await guild.fetch_member(user.id)
                except discord.NotFound as error:
                    raise AuthorizationError from error
            account_id = await self._accounts().account_id_for_identity(IdentityProvider.DISCORD, str(user.id))
        elif account_id is None:
            account_id = await self._bot.account_ids.resolve(self._accounts, user.id)

        actor = UserActor(
            discord_user_id=user.id,
            account_id=account_id,
            discord_role_ids=frozenset(role.id for role in member.roles) if member is not None else frozenset(),
            guild_id=None if guild is None else guild.id,
            is_bot_owner=await self._bot.is_owner(user),
            discord_guild_admin=member is not None and has_manage_server(member),
        )
        if memoize:
            setattr(source, _ACTOR_ATTRIBUTE, actor)
        return actor
