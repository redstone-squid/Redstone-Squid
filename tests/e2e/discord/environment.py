import asyncio
import importlib.metadata
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any, override
from unittest.mock import create_autospec, patch

import discord
import pytest
import simcord
from discord.ext import commands
from simcord import _settlement, interactions
from simcord._runtime import _CallbackRecord as CallbackRecord

from squid.bot.app import RedstoneSquid
from squid.bot.extensions import Extension, ExtensionManager
from squid.core.i18n import localization_for
from squid.core.permissions.application.services import PermissionService
from squid.core.settings.application import SettingsService
from squid.runtime import BotApplication, _wait_for_wake
from squid_i18n import localization_scope
from tests.support.accounts import InMemoryAccountService
from tests.support.acting import FollowsOpener
from tests.support.database import TEST_WORKER
from tests.support.runtime import ServingRuntime
from tests.support.services import bot_application, is_configured
from tests.support.settings import FakeSettingsUnitOfWork, settings_state

# SimCord 4.0.1 uses one deadline for two things: how long a settle may take in wall-clock time, and how far ahead a
# sleeping task or timer still counts as pending work. Parallel test workers can starve the loop past the default
# 5s without anything being stuck, but a later horizon makes settles wait in real time for poll and view timers.
# Every environment gets SETTLE_TIMEOUT, and the patched checks look only IDLE_HORIZON ahead.
# TODO(simcord#): remove once SimCord can configure the two separately.
if importlib.metadata.version("simcord") != "4.0.1":
    msg = "Check that the SimCord settle patch in tests/e2e/discord/environment.py still applies."
    raise RuntimeError(msg)
SETTLE_TIMEOUT = 30.0
IDLE_HORIZON = 5.0
_sleep_beyond_deadline = _settlement._sleep_waiter_beyond_deadline
_callback_beyond_deadline = _settlement._callback_is_parked


# The replacements keep SimCord's parameter names, `self` included, so they match its signatures.
def _sleep_beyond_horizon(self: _settlement._SettlementState, waiter: Any, deadline: float) -> bool:
    return _sleep_beyond_deadline(self, waiter, deadline - SETTLE_TIMEOUT + IDLE_HORIZON)


def _callback_beyond_horizon(self: _settlement._SettlementState, record: CallbackRecord, deadline: float) -> bool:
    return _callback_beyond_deadline(self, record, deadline - SETTLE_TIMEOUT + IDLE_HORIZON)


_settlement._sleep_waiter_beyond_deadline = _sleep_beyond_horizon
_settlement._callback_is_parked = _callback_beyond_horizon


class WorkspaceSettings(FollowsOpener, SettingsService):
    """Use the current Discord reader for each simulated service call."""


class CommandTestBot(RedstoneSquid):
    """Load only the extensions under test during the simulated Discord login."""

    @override
    async def setup_hook(self) -> None:
        # Command registration resolves its source labels while loading extensions.
        with localization_scope(localization_for("en")):
            await self.extension_manager.start(
                partial(commands.Bot.load_extension, self), partial(commands.Bot.unload_extension, self)
            )

    @override
    async def _remember_dm_locale(self, interaction: discord.Interaction) -> None:
        """Skip the background write, whose actor would replace the command's in the shared services."""


@asynccontextmanager
async def command_environment(
    *extensions: Extension,
    application: BotApplication | None = None,
) -> AsyncGenerator[tuple[RedstoneSquid, simcord.Env]]:
    application = application or bot_application()
    if not is_configured(application.accounts):
        application = replace(application, accounts=InMemoryAccountService())
    if not is_configured(application.settings):
        settings = WorkspaceSettings(
            permissions=create_autospec(PermissionService, instance=True),
            uow_factory=partial(FakeSettingsUnitOfWork, settings_state()),
            actor=TEST_WORKER.effective,
        )
        application = replace(application, settings=settings)
    bot = CommandTestBot(ServingRuntime(application).open)
    bot.extension_manager = ExtensionManager(extensions)
    # Screens compare an interaction's age with the real clock.
    simulated = simcord.run(bot, settle_timeout=SETTLE_TIMEOUT, start_time=datetime.now(UTC))

    async def wait_for_job(wake: asyncio.Event, interval: float) -> None:
        # A periodic job parks until its next tick or an explicit application wake.
        # Mark that external input before simulated login starts extension workers.
        await simulated._env.external_wait(_wait_for_wake(wake, interval), reason="next background job run")

    # SimCord 4.0.1 leaves authorizing_integration_owners empty, even in the bot's own guild.
    base_payload = interactions.base_payload

    def guild_payload(*args: Any, **kwargs: Any) -> tuple[Any, dict[str, Any]]:
        record, payload = base_payload(*args, **kwargs)
        if "guild_id" in payload:
            payload["authorizing_integration_owners"] = {"0": payload["guild_id"]}
        return record, payload

    with patch("squid.runtime._wait_for_wake", wait_for_job), patch.object(interactions, "base_payload", guild_payload):
        # The UI runtime starts inside the simulation so its background tasks inherit
        # SimCord's context-local webhook adapter, which carries interaction follow-ups.
        async with bot.background_tasks.running(), simulated as env, bot.ui.running():
            try:
                await bot.tree.sync()
                env.create_guild()
                yield bot, env
            finally:
                await bot.close()


def allow_idle_reaction_workers(bot: RedstoneSquid, env: simcord.Env, monkeypatch: pytest.MonkeyPatch) -> None:
    # The workers persist after each reaction. Only the queue read waits for external input.
    async def read_next[T](get: Callable[[], Awaitable[T]]) -> T:
        return await env.external_wait(get(), reason="next Discord reaction")

    for queue in bot.reactions._queues:
        monkeypatch.setattr(queue, "get", partial(read_next, queue.get))


def displayed_text(message: discord.Message) -> list[str]:
    view = discord.ui.LayoutView.from_message(message)
    return [item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay)]
