"""Discord commands for inspecting live UI sessions and operating their runtimes.

DevTools lets only the bot owner in by default; hosts can supply another authorization
check, which guards both `dev ui` and the Inspect UI message menu. The dashboard uses DevToolsRuntime for snapshots and operations, whose policy
separately controls which operations are enabled.
"""

from collections.abc import Awaitable, Callable
from typing import Self, override

import discord
from discord import app_commands
from discord.ext import commands
from discord.ext.commands import Context
from squid_i18n import source_text
from squid_reactivity.diagnostics import (
    EventLedger,
)
from squid_reactivity.topics import TopicBus
from squid_ui.chrome import default as default_chrome
from squid_ui.ext.discord.access import Owner
from squid_ui.ext.discord.cog import Cog
from squid_ui.ext.discord.commands import CommandResult, context_menu
from squid_ui.ext.discord.contracts import RequestSource
from squid_ui.ext.discord.devtools.runtime import (
    DevToolsRuntime,
)
from squid_ui.ext.discord.devtools.views import (
    DevToolsSection,
    OperationalInspector,
)
from squid_ui.ext.discord.live import find_message
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.request import Request, request
from squid_ui.ext.discord.response import Presented
from squid_ui.ext.discord.sessions import SessionManager
from squid_ui.profiling import Profiler

type DevToolsCheck[BotT: commands.Bot] = Callable[[BotT, discord.abc.User], Awaitable[bool]]
"""Whether this user may open devtools on this bot."""

SESSION_SECONDS = 300


def _command_wording(field: str) -> app_commands.locale_str:
    """Expose a Chrome field to the host's discord.py command translator."""
    return app_commands.locale_str(source_text(getattr(default_chrome, field), format="plain"), chrome_field=field)


async def _owner_only[BotT: commands.Bot](bot: BotT, user: discord.abc.User) -> bool:
    """Use discord.py's configured owner as the safe default authorization policy."""
    return await bot.is_owner(user)


async def open_devtools(
    source: RequestSource,
    *,
    runtime: DevToolsRuntime,
    action_ledger: EventLedger | None = None,
    focus: DevToolsSection | str = DevToolsSection.OVERVIEW,
    message_root_id: str | None = None,
    session_id: str | None = None,
    timeout: float | None = SESSION_SECONDS,
) -> MessageRoot:
    """Open a caller-owned dashboard until it closes, times out, or its host stops.

    The source must belong to an installed UI runtime. Its request scope owns the
    dashboard. The host command authorizes the caller before opening; the devtools
    runtime policy controls which operations the dashboard may execute.
    """
    current = await request(source)
    client = current.client
    inspector = OperationalInspector(
        runtime,
        client=client if isinstance(client, discord.Client) else None,
        action_ledger=action_ledger,
    )
    inspector.section = focus.value if isinstance(focus, DevToolsSection) else focus
    inspector.message_root_id = message_root_id
    inspector.session_id = session_id
    result = await current.respond(
        inspector,
        timeout=timeout,
        audience="personal" if current.interaction is not None else "public",
        access=Owner(current.user.id),
        session=None,
    )
    if not isinstance(result, Presented):
        message = "devtools dashboard delivery was abandoned"
        raise RuntimeError(message)  # noqa: TRY004 - Delivery failed; the caller supplied valid content.
    return result.root


class DevTools[BotT: commands.Bot](Cog[BotT]):
    """The unified ``!dev ui`` operational control plane.

    Pass a bot with an installed UI runtime; unloading the cog closes its dashboards.
    Supply an EventLedger observed by the host's observe_events scope to show
    action and background-work diagnostics. Creating this cog starts no observers.
    """

    def __init__(
        self,
        bot: BotT,
        check: DevToolsCheck[BotT] = _owner_only,
        manager: SessionManager | None = None,
        *,
        profiler: Profiler | None = None,
        scheduler: MessageRootScheduler | None = None,
        bus: TopicBus | None = None,
        runtime: DevToolsRuntime | None = None,
        action_ledger: EventLedger | None = None,
    ) -> None:
        super().__init__(bot)
        self._check = check
        self._runtime = runtime or DevToolsRuntime(
            sessions=manager,
            scheduler=scheduler,
            bus=bus,
            profiler=profiler,
        )
        self._manager = self._runtime.sessions
        self._scheduler = self._runtime.scheduler
        self._bus = self._runtime.bus
        self._profiler = self._runtime.profiler
        self._action_ledger = action_ledger or EventLedger(limit=200)

    @override
    # pyrefly: ignore[bad-override]  # MaybeCoro[bool] covers a coroutine; pyrefly drops the parameter
    async def cog_check(self, ctx: Context[BotT]) -> bool:  # pyright: ignore[reportIncompatibleMethodOverride]
        """Authorize every command through the single injected gate."""
        return await self._check(ctx.bot, ctx.author)

    @commands.hybrid_group(
        _command_wording("dev_name"),
        hidden=True,
        description=_command_wording("dev_help"),
    )
    @discord.app_commands.default_permissions(administrator=True)
    async def dev_group(self, ctx: Context[BotT]) -> None:
        """Development-only operational diagnostics."""
        await ctx.send_help("dev")

    @dev_group.command(
        _command_wording("dev_ui_name"),
        description=_command_wording("dev_ui_help"),
    )
    async def ui_command(self, ctx: Context[BotT]) -> None:
        """Open the operational dashboard."""
        if ctx.interaction is None and ctx.guild is not None:
            await ctx.send("Use `/dev ui` for a private inspection.")
            return
        await open_devtools(ctx, runtime=self._runtime, action_ledger=self._action_ledger)

    @context_menu(
        name=_command_wording("dev_inspect_name"),
        defer="private",
        default_permissions=discord.Permissions(administrator=True),
    )
    async def inspect_message(self, request: Request[Self, BotT], message: discord.Message) -> CommandResult:
        """Open the dashboard on the live message root that sent this message."""
        if not await self._check(self.bot, request.user):
            return "Only the bot's developers can inspect messages."
        root = find_message(message.id)
        if root is None:
            return "This message has no live UI. It has closed, or another process sent it."
        await open_devtools(
            request.source,
            runtime=self._runtime,
            action_ledger=self._action_ledger,
            focus=DevToolsSection.ROOTS,
            message_root_id=root.id,
        )
        return None


__all__ = ["DevTools", "DevToolsCheck", "open_devtools"]
