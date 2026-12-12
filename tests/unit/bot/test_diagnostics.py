"""Tests for reading a stored error report from Discord."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import cast, override
from uuid import NAMESPACE_URL, uuid5

import anyio
import discord
import pytest
from whenever import Instant

import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.diagnostics.screen import ERROR_CHROME, ErrorReportScreen
from squid.core.diagnostics.application import ErrorReportService
from squid.core.diagnostics.domain import EVERY_REPORT, ErrorReportFilters
from squid.core.diagnostics.models import ErrorReport
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid_ui.ext.discord import MessageRoot, Owner
from squid_ui.ext.discord.testing import commit_render, interaction_harness
from squid_ui.pages import PagePosition
from squid_ui.runtime import UIExecutionHost
from squid_ui.testing import RecordingResponder, press_event
from tests.support.discord import make_layout_bot


@asynccontextmanager
async def running_execution_host() -> AsyncGenerator[UIExecutionHost]:
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            host = UIExecutionHost()
            await tasks.start(host.run)
            try:
                yield host
            finally:
                await host.close()


def make_report(
    reference: str = "abc123",
    *,
    traceback: str = "Traceback (most recent call last):\n  File 'a.py', line 1\nValueError: boom\n",
    log_tail: tuple[str, ...] = (),
    work_lost: bool = False,
) -> ErrorReport:
    return ErrorReport(
        id=uuid5(NAMESPACE_URL, reference),
        correlation_id=f"{reference}-full",
        reference=reference,
        occurred_at=Instant.from_utc(2026, 8, 19, 12),
        expires_at=Instant.from_utc(2026, 8, 26, 12),
        surface="app_command",
        origin="build submit",
        exception_type="ValueError",
        message="boom",
        traceback=traceback,
        log_tail=list(log_tail),
        work_lost=work_lost,
    )


def make_screen(
    reports: tuple[ErrorReport, ...] = (),
    *,
    report: ErrorReport | None = None,
    matches: int = 1,
    can_clear: bool = False,
) -> ErrorReportScreen:
    operations = ErrorReportRecorder(reports, report=report, matches=matches)

    async def load_reports() -> ErrorReportRecorder:
        return operations

    return ErrorReportScreen(
        load_reports,
        reference=report.reference if report is not None else None,
        can_clear=can_clear,
        authorize_clear=Authorizer(allowed=True) if can_clear else None,
    )


class ErrorReportRecorder(ErrorReportService):
    def __init__(
        self,
        reports: tuple[ErrorReport, ...],
        *,
        report: ErrorReport | None,
        matches: int,
    ) -> None:
        self.reports = reports
        self.report = report
        self.matches = matches
        self.recent_calls: list[tuple[int, bool]] = []
        self.clear_calls = 0

    @override
    async def lookup(self, reference: str, *, prefix: bool = False) -> tuple[ErrorReport, int]:
        assert self.report is not None
        assert reference == self.report.reference
        assert prefix
        return self.report, self.matches

    @override
    async def recent(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, filters: ErrorReportFilters = EVERY_REPORT
    ) -> Page[ErrorReport]:
        self.recent_calls.append((page_size, filters.work_lost_only))
        return offset_page(self.reports, offset=selector.offset, page_size=page_size)

    @override
    async def clear_all(self) -> int:
        self.clear_calls += 1
        return 3


class Authorizer:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed

    async def __call__(self) -> bool:
        return self.allowed


def decision_event(responder: RecordingResponder) -> sp.TransitionEvent[sp.DecisionState]:
    return sp.TransitionEvent(
        source=press_event(responder=responder),
        action="approve",
        previous=sp.DecisionState(),
        state=sp.DecisionState("approve"),
    )


async def message_root_browser(
    browser: ErrorReportScreen, *, execution_host: UIExecutionHost
) -> tuple[MessageRoot, discord.ui.LayoutView]:
    """Load browser data before the synchronous rendering assertions."""
    await browser.on_load()
    browser._loaded = True
    bot = make_layout_bot()
    message_root = bot.ui.mount(browser, access=Owner(1), chrome=ERROR_CHROME, execution_host=execution_host)
    if browser._browser is not None:
        assert browser._browser.session.operation is not None
        await browser._browser.session.operation
    return message_root, commit_render(message_root)


async def open_report(message_root: MessageRoot, interaction: discord.Interaction, report: ErrorReport) -> None:
    """Use the Browser's semantic action whether the planner chose buttons or a select."""
    prefix = "error-reports.open"
    key = next(
        key for key in message_root._presenter.publication.handlers if key.endswith((prefix, f"{prefix}.{report.id}"))
    )
    values = None if key.endswith(f".{report.id}") else [str(report.id)]
    await message_root.dispatch(key, interaction, values)


def _texts(view: discord.ui.LayoutView) -> list[str]:
    return [c.content for c in view.walk_children() if isinstance(c, discord.ui.TextDisplay)]


async def test_opening_a_listed_report_replaces_the_list_in_place() -> None:
    async with running_execution_host() as execution_host:
        other = make_report("another")
        other.reference = "aaa111"
        browser = make_screen((other, make_report("aaa111")))
        message_root, _ = await message_root_browser(browser, execution_host=execution_host)
        interaction = interaction_harness()

        await open_report(message_root, interaction, browser.reports[1])

        payload = str(interaction.edits[-1].kwargs["view"].to_components())
        assert "Error `aaa111-full`" in payload
        assert "Full ID" not in payload
        assert "Full report" not in payload
        assert "ValueError: boom" in payload
        assert "Back" in payload


async def test_a_long_traceback_is_readable_past_one_page() -> None:
    async with running_execution_host() as execution_host:
        frames = "\n".join(f"  File 'module{index}.py', line {index}, in frame{index}" for index in range(300))
        browser = make_screen(report=make_report(traceback=f"Traceback:\n{frames}\nValueError: boom"))
        message_root, view = await message_root_browser(browser, execution_host=execution_host)

        # The failing frame is at the end, so that is where the report opens.
        first_shown = next(text for text in _texts(view) if text.startswith("```"))
        assert "ValueError: boom" in first_shown
        assert message_root.plan is not None
        pager = next(pager for pager in message_root.plan.scene.pagers if pager.key == "traceback")
        assert pager.pages is not None
        assert pager.page == pager.pages - 1
        assert pager.pages > 1
        assert any(f"Traceback — page {pager.pages} of {pager.pages}" in text for text in _texts(view))
        assert all("the attachment has the whole report" not in text for text in _texts(view))

        message_root.presentation.move_cursor("traceback", PagePosition())
        earliest = commit_render(message_root)
        assert "frame0" in "\n".join(_texts(earliest))


async def test_choosing_a_report_attaches_its_full_text() -> None:
    async with running_execution_host() as execution_host:
        browser = make_screen((make_report("aaa111"),))
        message_root, _ = await message_root_browser(browser, execution_host=execution_host)
        interaction = interaction_harness()

        await open_report(message_root, interaction, browser.reports[0])

        attachments = interaction.edits[-1].kwargs["attachments"]
        assert [file.filename for file in attachments] == ["error-aaa111.txt"]


async def test_filtering_reloads_from_the_service() -> None:
    screen = make_screen((make_report(),))
    await screen.on_load()
    responder = RecordingResponder()

    await screen._toggle_filter(press_event(responder=responder))

    assert screen.work_lost_only is True
    assert isinstance(cast(ErrorReportRecorder, await screen._open_reports()), ErrorReportRecorder)
    assert cast(ErrorReportRecorder, await screen._open_reports()).recent_calls[-1] == (100, True)


async def test_clear_finishes_once_with_a_terminal_count() -> None:
    screen = make_screen((make_report(),), can_clear=True)
    async with sd.testing.stage(screen) as ui:
        await ui.press("clear")
        control = ui.control("clear-errors.confirm")
        await ui.press(control)
        assert await screen.wait() == sd.Completed(3)
        assert ui.root.finished
        await ui.root.dispatch(control.key, interaction_harness(user_id=1))

    assert screen.cleared_count == 3
    assert isinstance(cast(ErrorReportRecorder, await screen._open_reports()), ErrorReportRecorder)
    assert cast(ErrorReportRecorder, await screen._open_reports()).clear_calls == 1


async def test_clear_rechecks_permission_before_deleting() -> None:
    screen = make_screen((make_report(),), can_clear=True)
    await screen.on_load()
    screen._authorize_clear = Authorizer(allowed=False)
    responder = RecordingResponder()

    await screen._clear(decision_event(responder))

    assert isinstance(cast(ErrorReportRecorder, await screen._open_reports()), ErrorReportRecorder)
    assert cast(ErrorReportRecorder, await screen._open_reports()).clear_calls == 0
    assert len(responder.notices) == 1
    assert responder.finished is False


@pytest.mark.parametrize("hide", [False, True])
async def test_live_updates_preserve_the_open_report_and_stop_with_the_screen(
    monkeypatch: pytest.MonkeyPatch, *, hide: bool
) -> None:
    import asyncio

    from anyio.abc import TaskStatus

    from squid.bot.diagnostics.refresh import ErrorReportRefresh

    stopped = anyio.Event()

    class ObservedRefresh(ErrorReportRefresh):
        def __init__(self, check: Callable[[], Awaitable[bool]]) -> None:
            super().__init__(check, interval=0.001)

        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            try:
                await super().run(task_status=task_status)
            finally:
                stopped.set()

    monkeypatch.setattr("squid.bot.diagnostics.screen.ErrorReportRefresh", ObservedRefresh)
    async with running_execution_host() as execution_host:
        screen = make_screen((make_report("aaa111"),))
        root, _ = await message_root_browser(screen, execution_host=execution_host)
        await root.runtime.wait_services_ready()
        await open_report(root, interaction_harness(), screen.reports[0])
        original_browser = screen._browser
        assert screen._updates is not None
        assert isinstance(cast(ErrorReportRecorder, await screen._open_reports()), ErrorReportRecorder)
        cast(ErrorReportRecorder, await screen._open_reports()).reports = (make_report("bbb222"), make_report("aaa111"))
        while not screen._updates.changed.pending:
            await asyncio.sleep(0)
        assert screen._updates.changed.pending
        assert screen._updates._shown != tuple(
            report.id for report in cast(ErrorReportRecorder, await screen._open_reports()).reports
        )
        await screen._updates.changed.resolve()
        assert screen._updates.changed.value is True
        view = commit_render(root)
        text = "\n".join(_texts(view))
        assert "report list has changed" in text
        assert "Error `aaa111-full`" in text
        assert screen._browser is original_browser
        assert tuple(report.reference for report in screen.reports) == ("aaa111",)
        if hide:
            screen.confirming_clear = True
            commit_render(root)
            await root.runtime.wait_services()
            assert stopped.is_set()
            assert not root.finished
        await root.finish(disable=False)
        assert stopped.is_set()
