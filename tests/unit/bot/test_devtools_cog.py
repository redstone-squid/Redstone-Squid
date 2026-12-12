"""The host supplies development policy and its session manager to library devtools."""

from dataclasses import dataclass, field
from typing import Any, cast

from squid.bot.devtools_cog import _authorized, setup
from squid_reactivity.diagnostics import EventLedger
from squid_ui.ext.discord import SessionManager, install
from squid_ui.ext.discord.devtools import DevTools
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.testing import AsyncCallRecorder
from squid_ui.profiling import MemoryProfiler


@dataclass(frozen=True)
class UIRuntime:
    scheduler: MessageRootScheduler


@dataclass(eq=False)
class Bot:
    sessions: SessionManager | None = None
    ui: UIRuntime | None = None
    development_mode: bool = False
    action_ledger: EventLedger = field(default_factory=EventLedger)
    add_cog: AsyncCallRecorder = field(default_factory=AsyncCallRecorder)
    is_owner: AsyncCallRecorder = field(default_factory=lambda: AsyncCallRecorder(result=True))


@dataclass(frozen=True)
class Context:
    bot: Bot
    author: object


async def test_setup_adds_the_generic_cog_with_the_host_manager() -> None:
    manager = SessionManager()
    profiler = MemoryProfiler()
    scheduler = MessageRootScheduler(profiler=profiler)
    bot = Bot(sessions=manager, ui=UIRuntime(scheduler))

    runtime = install(cast(Any, bot))
    await setup(cast(Any, bot))

    cog = bot.add_cog.await_args.args[0]
    assert isinstance(cog, DevTools)
    assert cog._action_ledger is bot.action_ledger
    assert cog._manager is manager
    assert cog._scheduler is scheduler
    assert cog._profiler is profiler
    assert cog.ui is runtime.scope_for(cog)
    await runtime.close()


async def test_host_gate_requires_development_mode_and_ownership() -> None:
    bot = Bot()
    ctx = Context(bot=bot, author=object())

    assert not await _authorized(cast(Any, ctx))
    bot.is_owner.assert_not_awaited()

    bot.development_mode = True
    assert await _authorized(cast(Any, ctx))
