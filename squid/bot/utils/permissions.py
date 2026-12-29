"""Translate Discord callers into permission subjects and enforce declared nodes.

requires supplies checks for discord.py commands; enforce performs the same
check from a command body, component callback, or context-menu handler. Grants carries
a viewer's permissions into a screen. member_can_view asks Discord's own permissions.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Any, Concatenate, Protocol, Self

import discord
from discord import app_commands
from discord.ext.commands import CheckFailure, Context, NoPrivateMessage, check

import squid_ui as ui
from squid.bot._types import GuildMessageable
from squid.core.actors import UserActor
from squid.core.i18n import tr
from squid.core.permissions.domain import CATALOGUE, CheckMode, PermissionNode
from squid.core.permissions.errors import PermissionDeniedError, require_check
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import Request

if TYPE_CHECKING:
    from discord.ext.commands._types import Check

    import squid.bot.app


class PermissionNodeRequired(PermissionDeniedError, CheckFailure):
    """Discord command-check form of the shared ACL denial."""


async def allows(caller: Request[Any, squid.bot.app.RedstoneSquid], node: PermissionNode | str) -> bool:
    """Whether the user behind `caller` holds `node`."""
    subject = await caller.client.actors.resolve(caller)
    return (await caller.client.current_application().permissions.check(subject, node)).allowed


@dataclass(frozen=True, slots=True)
class Grants:
    """The permission nodes a viewer held when a screen opened, and a way to recheck them.

    Screens test membership (`node in grants`) to choose which controls to show, and recheck
    before acting with `requires_grant` or `confirm`, because permissions can change while a
    screen stays open. Services still enforce their own checks; the recheck only turns a refusal
    into a short notice.
    """

    held: frozenset[PermissionNode]
    check: Callable[[PermissionNode], Awaitable[bool]]

    @classmethod
    async def load(
        cls,
        caller: Request[Any, squid.bot.app.RedstoneSquid],
        *nodes: PermissionNode,
        subject: UserActor | None = None,
    ) -> Self:
        """Use an actor already resolved for this request only for the opening check."""

        async def check(node: PermissionNode) -> bool:
            return await allows(caller, node)

        if not nodes:
            return cls(frozenset(), check)
        if subject is None:
            subject = await caller.client.actors.resolve(caller)
        result = await caller.client.current_application().permissions.check(subject, *nodes)
        allowed = result.allowed_nodes
        return cls(frozenset(node for node in nodes if node.name in allowed), check)

    def __contains__(self, node: PermissionNode) -> bool:
        return node in self.held

    async def allows(self, *nodes: PermissionNode) -> bool:
        """Whether the viewer currently holds any of `nodes`."""
        for node in nodes:
            if await self.check(node):
                return True
        return False

    async def confirm(
        self, event: ui.interactions.ActionResponder, *nodes: PermissionNode, denied: TextLike | None = None
    ) -> bool:
        """Like `allows`, but tell the viewer when they no longer hold any of `nodes`.

        `denied` replaces the generic refusal, for a screen that can say what was refused.
        """
        if await self.allows(*nodes):
            return True
        await event.notice(denied or tr(t"permission-revoked = You are no longer allowed to do this."))
        return False


class _HasGrants(Protocol):
    @property
    def grants(self) -> Grants: ...


def requires_grant[OwnerT: _HasGrants, **P](
    *nodes: PermissionNode, denied: TextLike | None = None
) -> Callable[[Callable[Concatenate[OwnerT, P], Awaitable[None]]], Callable[Concatenate[OwnerT, P], Awaitable[None]]]:
    """Run a screen's event handler only while the viewer still holds one of `nodes`.

    The handler's owner exposes `grants`, and one of the handler's arguments is the action
    event; otherwise the handler is skipped after `Grants.confirm` tells the viewer why.
    Handlers that choose the node at runtime call `confirm` themselves.
    """

    def decorate(
        handler: Callable[Concatenate[OwnerT, P], Awaitable[None]],
    ) -> Callable[Concatenate[OwnerT, P], Awaitable[None]]:
        @wraps(handler)
        async def guarded(owner: OwnerT, *args: P.args, **kwargs: P.kwargs) -> None:
            event = next(arg for arg in (*args, *kwargs.values()) if isinstance(arg, ui.ActionEvent))
            if await owner.grants.confirm(event, *nodes, denied=denied):
                await handler(owner, *args, **kwargs)

        return guarded

    return decorate


async def enforce(
    caller: Request[Any, squid.bot.app.RedstoneSquid],
    *nodes: PermissionNode | str,
    mode: CheckMode = "all",
) -> None:
    """Check an interaction's permission nodes and raise the shared command-check error.

    The common error presenter renders the same refusal for commands and component
    actions, including a distinct explanation for forbid rules.

    Raises:
        PermissionNodeRequired: The caller does not satisfy the requested mode.
    """
    resolved = tuple(CATALOGUE[node] if isinstance(node, str) else node for node in nodes)
    subject = await caller.client.actors.resolve(caller)
    result = await caller.client.current_application().permissions.check(subject, *resolved, mode=mode)
    require_check(result, error_type=PermissionNodeRequired)


def requires(
    *nodes: PermissionNode | str,
    mode: CheckMode = "all",
    guild_only: bool = False,
) -> Check[Context[squid.bot.app.RedstoneSquid]]:
    """Require permission nodes, decided by the permission engine.

    `mode="any"` passes when the caller holds one of the nodes, for a command
    reachable by more than one route. Node names are validated against the
    catalogue at import time, so a typo fails at startup rather than denying a
    real user at runtime.
    """
    if not nodes:
        msg = "requires() needs at least one permission node."
        raise ValueError(msg)
    resolved = tuple(CATALOGUE[node] if isinstance(node, str) else node for node in nodes)

    async def predicate(ctx: Context[squid.bot.app.RedstoneSquid]) -> bool:
        if guild_only and ctx.guild is None:
            raise NoPrivateMessage()
        subject = await ctx.bot.actors.resolve(ctx)
        result = await ctx.bot.current_application().permissions.check(subject, *resolved, mode=mode)
        require_check(result, error_type=PermissionNodeRequired)
        return True

    # Stamped on the predicate so the command permissions test can read a command's real
    # contract instead of guessing it from a check's name. Both checkers type a function object
    # as FunctionType, which has no room for an extra attribute even though Python does.
    predicate.__squid_nodes__ = tuple(node.name for node in resolved)  # pyrefly: ignore[missing-attribute]  # pyright: ignore[reportFunctionMemberAccess]
    predicate.__squid_mode__ = mode  # pyrefly: ignore[missing-attribute]  # pyright: ignore[reportFunctionMemberAccess]
    return check(predicate)


def hide_unless[CommandT](**permissions: bool) -> Callable[[CommandT], CommandT]:
    """Keep a command out of the picker of viewers lacking these Discord permissions.

    Visibility only: guild admins can override it per command, so `requires(...)`
    stays the gate. Discord reads the field on top-level commands only and ignores
    it on subcommands.
    """
    return app_commands.default_permissions(**permissions)


async def member_can_view(channel: discord.abc.Messageable | discord.abc.GuildChannel | None, member_id: int) -> bool:
    """Whether a member can see a channel, including membership of a private thread. False when Discord won't say."""
    if not isinstance(channel, GuildMessageable):
        return False
    try:
        member = channel.guild.get_member(member_id) or await channel.guild.fetch_member(member_id)
        permissions = channel.permissions_for(member)
        if not permissions.view_channel:
            return False
        if isinstance(channel, discord.Thread) and channel.is_private() and not permissions.manage_threads:
            await channel.fetch_member(member_id)
    except discord.HTTPException, discord.ClientException:
        return False
    return True
