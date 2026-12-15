"""Discord process entry-point lifecycle tests."""

from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self, cast, override

import discord
import pytest
from discord.ext.commands import Bot, Context
from pydantic import SecretStr
from pytest_mock import MockerFixture

import squid_ui.ext.discord as sd
from squid.bot import app as bot_app
from squid.bot.extensions import ExtensionManager
from squid.config import BotProcessConfig, DatabaseConfig, DiagnosticsConfig, DiscordConfig, VerificationConfig
from squid.runtime import ApplicationRuntime, BackgroundTaskSupervisor
from squid_reactivity.topics import LocalTopicBus
from squid_ui.content.text import Localization
from squid_ui.ext.discord import Config
from squid_ui.ext.discord.testing import AsyncCallRecorder, ContextHarness, MessageHarness
from tests.support.database import TEST_WORKER
from tests.support.runtime import SchedulingRecorder
from tests.support.services import bot_application


@dataclass
class TreeRecorder:
    def get_commands(self) -> list[Any]:
        return []

    set_translator: AsyncCallRecorder = field(default_factory=AsyncCallRecorder)


@dataclass(frozen=True)
class UIRuntimeRecorder:
    job: Any

    def run(self) -> Any:
        return self.job


class ProcessBot(bot_app.RedstoneSquid):
    def __init__(self) -> None:
        self.background_tasks = BackgroundTaskSupervisor()
        self.starts: list[str] = []

    @override
    async def start(self, token: str, *, reconnect: bool = True) -> None:
        self.starts.append(token)

    @override
    async def __aenter__(self) -> Self:
        return self

    @override
    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc_value: BaseException | None, traceback: TracebackType | None
    ) -> None:
        pass


async def test_run_bot_starts_log_capture(mocker: MockerFixture) -> None:
    """Background jobs can log an exception and continue; log capture turns those failures into reports."""
    config = BotProcessConfig.model_construct(
        discord=DiscordConfig(token=SecretStr("discord-token")),
        database=DatabaseConfig(url=SecretStr("postgresql+asyncpg://localhost/test")),
        verification=VerificationConfig(code_pepper=SecretStr("test-pepper")),
        diagnostics=DiagnosticsConfig(capture_logged_errors=True, log_capture_queue=16),
    )
    application = bot_application()
    runtime = ApplicationRuntime(lambda _context: application, AsyncCallRecorder(), AsyncCallRecorder())
    bot = ProcessBot()
    mocker.patch.object(bot_app, "create_bot_runtime", return_value=runtime)
    mocker.patch.object(bot_app, "RedstoneSquid", return_value=bot)
    mocker.patch.object(bot_app, "ProcessHealthServer", return_value=mocker.MagicMock())
    start = mocker.patch.object(bot_app, "start_log_capture")

    await bot_app._run_bot(config)

    start.assert_called_once()
    (supervisor, reports), options = start.call_args
    assert supervisor is bot.background_tasks
    assert reports(TEST_WORKER) is application.error_reports
    assert options == {"enabled": True, "capacity": 16}


async def test_failed_prefix_command_marks_its_invocation_span(mocker: MockerFixture) -> None:
    bot = bot_app.RedstoneSquid.__new__(bot_app.RedstoneSquid)
    runtime = sd.install(cast(discord.Client, bot), Config(localization=lambda _source: _localization("en-GB")))
    bot.ui = cast(Any, runtime)
    context = cast(Context[Any], ContextHarness(message=MessageHarness(), bot=bot, user_id=7).source)
    context.command = mocker.Mock(qualified_name="admin sync")
    context.guild = None
    context.channel = None  # type: ignore[assignment]
    context.command_failed = True
    mocker.patch.object(Bot, "invoke", new=AsyncCallRecorder())
    span = mocker.Mock()
    span_context = mocker.MagicMock()
    span_context.__enter__.return_value = span
    trace = mocker.patch.object(bot_app, "trace_span", return_value=span_context)

    await bot_app.RedstoneSquid.invoke(bot, context)
    await runtime.close()

    assert trace.call_args.args[0] == "discord.command admin sync"
    span.set_error.assert_called_once_with()


async def _localization(locale: str) -> Localization:
    return Localization(locale=locale)


@pytest.mark.parametrize("bridge_enabled", [False, True])
async def test_setup_hook_supervises_layout_jobs(mocker: MockerFixture, bridge_enabled: bool) -> None:
    bot = bot_app.RedstoneSquid.__new__(bot_app.RedstoneSquid)
    bot.background_tasks = SchedulingRecorder()
    bot.__dict__["_BotBase__tree"] = TreeRecorder()
    bot.topic_bus = LocalTopicBus()
    bot.topic_bridge = None
    bot.development_mode = False
    bot.__dict__["layout_profiler"] = object()
    bot.extension_manager = ExtensionManager(())
    run = AsyncCallRecorder()
    layout_job = run()
    metrics_job = run()
    bridge_job = run() if bridge_enabled else None
    bridge = mocker.Mock()
    bridge.run.return_value = bridge_job
    open_bridge = mocker.AsyncMock(return_value=bridge) if bridge_enabled else None
    application = bot_application(open_topic_bridge=open_bridge)
    bot.__dict__["_open_application"] = lambda _context: application
    bot.interaction_metrics = cast(Any, UIRuntimeRecorder(metrics_job))
    bot.__dict__["ui"] = UIRuntimeRecorder(layout_job)
    mocker.patch.object(bot_app, "start_permission_epoch_watch")

    try:
        await bot_app.RedstoneSquid.setup_hook(bot)

        expected = [
            (layout_job, "layout-runtime"),
            (metrics_job, "interaction-metrics"),
        ]
        if open_bridge is not None:
            assert bridge_job is not None
            open_bridge.assert_awaited_once_with(bot.topic_bus)
            assert bot.topic_publisher is bridge
            expected.append((bridge_job, "layout-topic-bridge"))
        assert bot.background_tasks.starts == expected
    finally:
        layout_job.close()
        metrics_job.close()
        if bridge_job is not None:
            bridge_job.close()
