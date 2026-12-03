"""Browse stored error reports and download complete traceback and log attachments.

The mounted screen owns reader access and expiry. Periodic checks compare the
recent report IDs and offer refresh without replacing the report being read.
"""

import dataclasses
import io
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, cast, override

import discord

import squid_ui as sl
import squid_ui.ext.discord as sd
import squid_ui_widgets as sp
from squid.bot.diagnostics.refresh import ErrorReportRefresh
from squid.bot.ui import CHROME, tr
from squid.core.actors import ActingContext
from squid.core.diagnostics.domain import EVERY_REPORT, ErrorReportFilters
from squid.core.diagnostics.models import ErrorReport
from squid.core.pagination import Page
from squid_i18n import md_tr
from squid_reactivity.resources import Resource
from squid_ui.ext.discord import primitives
from squid_ui.ext.discord.target_types import ComponentsV2Target

SESSION_SECONDS = 300
RECENT_LIMIT = 100


class ErrorReportOperations(Protocol):
    """Service operations required by the live diagnostics screen."""

    async def lookup(
        self, reference: str, *, context: ActingContext, prefix: bool = False
    ) -> tuple[ErrorReport, int]: ...

    async def recent(
        self, *, context: ActingContext, page_size: int = 20, filters: ErrorReportFilters = EVERY_REPORT
    ) -> Page[ErrorReport]: ...

    async def clear_all(self, *, context: ActingContext) -> int: ...


def _traceback_footer(ctx: sl.LayoutContext) -> sl.TextLike:
    region = ctx.region()
    selection = region.selection.require()
    assert selection is not None
    page, pages = selection.number.require(), region.page_count.require()
    section = tr(t"diagnostics-view-traceback = Traceback")
    return md_tr(t"diagnostics-attachment-page-hint = {section} — page {page} of {pages}")


# Earlier and Later page through a traceback, which opens at its last frame. Chrome applies to
# the whole screen, but the traceback is its only Previous/Next pager: the report list is newest
# first and labels its own steps through the browser's chronology.
ERROR_CHROME = dataclasses.replace(
    CHROME,
    not_yours=tr(t"diagnostics-controls-not-owner = These error controls belong to someone else."),
    previous=tr(t"diagnostics-view-earlier = Earlier"),
    next=tr(t"diagnostics-view-later = Later"),
)


class _ReportUpdates(sl.Component[ComponentsV2Target, sd.Request]):
    """Check for report changes without replacing the browser the reader is using."""

    def __init__(
        self,
        operations: ErrorReportOperations,
        shown: tuple[ErrorReport, ...],
        *,
        context: Callable[[], Awaitable[ActingContext]],
        work_lost_only: bool,
        refresh: Callable[[sl.PressEvent], Awaitable[None]],
        list_actions: Callable[[], tuple[_ListAction, ...]],
    ) -> None:
        self._operations = operations
        self._context = context
        self._shown = tuple(report.id for report in shown)
        self._work_lost_only = work_lost_only
        self._notice = _ReportUpdateNotice()
        self._controls = _ReportUpdateControls(refresh, list_actions)
        self.monitor = self.own(ErrorReportRefresh(self._check))

    @property
    def changed(self) -> Resource[bool]:
        return self.monitor.changes

    async def _check(self) -> bool:
        page = await self._operations.recent(
            context=await self._context(),
            page_size=RECENT_LIMIT,
            filters=ErrorReportFilters(work_lost_only=self._work_lost_only),
        )
        return tuple(report.id for report in page.items) != self._shown

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, sd.Request], ...]:
        self.provide(_REPORT_MONITOR, self.monitor)
        return self._notice, self._controls


_REPORT_MONITOR = sl.runtime.ContextKey[ErrorReportRefresh]("report-monitor")


class _ReportUpdateNotice(sl.Component[ComponentsV2Target, sd.Request]):
    """Display the shared monitor's latest comparison without changing the open report."""

    @override
    def render(self) -> list[sl.LayoutNode[ComponentsV2Target, sd.Request]]:
        status = self.inject(_REPORT_MONITOR).changes.status
        changed = (
            status.value
            if isinstance(status, sl.resources.Ready)
            else (status.previous.value if status.previous is not None else False)
        )
        nodes: list[sl.LayoutNode[ComponentsV2Target, sd.Request]] = []
        if isinstance(status, sl.resources.Failed):
            nodes.append(
                sl.note(
                    tr(t"diagnostics-update-check-failed = Could not check for updates. You can still refresh reports.")
                )
            )
        elif changed:
            nodes.append(
                sl.note(tr(t"diagnostics-report-list-stale = The report list has changed. Refresh when you are ready."))
            )
        return nodes


type _ListAction = sl.semantic.Action | sl.semantic.Toggle


class _ReportUpdateControls(sl.Component[ComponentsV2Target, sd.Request]):
    """Keep manual refresh available while automatic checks load or fail.

    The screen's other list controls join Refresh here, so the list ends with one row of controls.
    """

    def __init__(
        self,
        refresh: Callable[[sl.PressEvent], Awaitable[None]],
        list_actions: Callable[[], tuple[_ListAction, ...]],
    ) -> None:
        self._refresh = refresh
        self._list_actions = list_actions

    @override
    def render(self) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        status = self.inject(_REPORT_MONITOR).changes.status
        changed = isinstance(status, sl.resources.Ready) and status.value
        return sl.actions(
            sl.action(
                tr(t"diagnostics-view-refresh-reports = Refresh reports"),
                self._refresh,
                key="refresh",
                tone=sl.Tone.INFO if changed else sl.Tone.NEUTRAL,
            ),
            *self._list_actions(),
            key="report-updates",
            overflow="menu",
        )


class ErrorReportScreen(sd.Screen[int]):
    """Browse reports and complete with the number removed when clearing them."""

    policy = sd.ResponseSpec(
        nav=sd.navigation_controls.page_jump_nav,
        timeout=SESSION_SECONDS,
        audience=sd.Private(
            tr(
                t"diagnostics-path-privacy-warning = An error report names "
                t"internal paths, so it is never posted in a channel."
            )
        ),
        chrome=ERROR_CHROME,
        session=sd.SessionSpec("errors"),
        # The report monitor checks for new errors in the background; its notice needs a redraw.
        live_updates=True,
    )

    work_lost_only: bool = sl.state(False)
    confirming_clear: bool = sl.state(False)
    cleared_count: int | None = sl.state(None)
    _reports: tuple[ErrorReport, ...] = sl.state((), opaque=True)
    _updates: _ReportUpdates | None = sl.state(None, opaque=True)
    _browser: sp.Browser[ErrorReport, ComponentsV2Target, sd.Request] | None = sl.state(None, opaque=True)

    def __init__(
        self,
        operations: ErrorReportOperations,
        *,
        context: Callable[[], Awaitable[ActingContext]],
        reference: str | None = None,
        can_clear: bool = False,
        authorize_clear: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        self._operations = operations
        self._context = context
        self._reference = reference
        self._can_clear = can_clear
        self._authorize_clear = authorize_clear
        self._detail: ErrorReport | None = None
        self._matches = 1
        self._clear_decision = sp.confirm(
            sl.section(
                sl.paragraph(
                    tr(t"diagnostics-delete-warning = This permanently deletes reports that have not expired yet.")
                ),
                title=sl.heading(tr(t"diagnostics-view-clear-every-error-report = Clear every error report?")),
            ),
            key="clear-errors",
            on_confirm=self._clear,
            on_cancel=self._cancel_clear,
            confirm_label=tr(t"diagnostics-view-delete-reports = Delete reports"),
        )

    @override
    async def on_load(self) -> None:
        """Load a requested reference or the recent-report list when the screen mounts."""
        if self._reference is not None:
            self._detail, self._matches = await self._operations.lookup(
                self._reference, context=await self._context(), prefix=True
            )
            return
        await self._load_recent()

    async def _load_recent(self) -> None:
        page = await self._operations.recent(
            context=await self._context(),
            page_size=RECENT_LIMIT,
            filters=ErrorReportFilters(work_lost_only=self.work_lost_only),
        )
        self._reports = page.items
        self._updates = _ReportUpdates(
            self._operations,
            self._reports,
            context=self._context,
            work_lost_only=self.work_lost_only,
            refresh=self._refresh_reports,
            list_actions=self._list_actions,
        )
        self._browser = sp.Browser(
            sl.sources.list_source(self._reports),
            key="error-reports",
            identity=lambda report: report.reference,
            label=lambda report: report.reference,
            summary=_list_line,
            detail=lambda report: self._render_report(report, 1),
            fetch_size=10,
            title=tr(t"diagnostics-view-recent-errors = Recent errors"),
            empty=tr(t"diagnostics-no-recent-errors = Nothing has failed within the retention window."),
            chronology=sl.sources.Chronology.NEWEST_FIRST,
        )

    @property
    def reports(self) -> tuple[ErrorReport, ...]:
        """The reports the list offers."""
        return self._reports

    @override
    def render(self) -> sl.Document[ComponentsV2Target, sd.Request]:
        if self.cleared_count is not None:
            count = self.cleared_count
            return sl.Document(
                (
                    sl.section(
                        sl.paragraph(
                            md_tr(
                                t"diagnostics-view-deleted-stored-error-reports = Deleted {count} stored error reports.",
                            )
                        ),
                        title=sl.heading(tr(t"diagnostics-view-errors-cleared = Errors cleared")),
                    ),
                )
            )
        if self.confirming_clear:
            return sl.Document((self._clear_decision,))
        if self._detail is not None:
            return sl.Document((self._render_report(self._detail, self._matches),))
        if self._browser is None:
            return sl.Document((sl.status(tr(t"diagnostics-view-loading-error-reports = Loading error reports.")),))
        assert self._updates is not None
        return sl.Document((self._browser, self._updates))

    def _list_actions(self) -> tuple[_ListAction, ...]:
        filter_toggle = sl.toggle(
            tr(t"diagnostics-view-work-lost-only = Work lost only"),
            key="filter",
            on=self.work_lost_only,
            on_change=self._toggle_filter,
        )
        if not self._can_clear:
            return (filter_toggle,)
        return (
            filter_toggle,
            sl.action(
                tr(t"diagnostics-view-clear-all = Clear all"), self._confirm_clear, key="clear", tone=sl.Tone.DANGER
            ),
        )

    def _render_report(self, report: ErrorReport, matches: int) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        identifier = sl.inline_code(report.correlation_id)
        traceback_text: sl.TextLike = report.traceback.strip() or tr(
            t"diagnostics-view-no-traceback-was-recorded = No traceback was recorded."
        )
        children: list[sl.LayoutNode[ComponentsV2Target, sd.Request]] = [
            sd.v2.heading(md_tr(t"diagnostics-view-error = Error {identifier}")),
            # Opens at the end because the failing frame is the last one.
            sd.v2.code(
                traceback_text,
                overflow=primitives.Paginate(key="traceback", page=-1, footer=_traceback_footer),
            ),
        ]
        if report.log_tail:
            # The run-up to the failure: its last lines matter most, so it trims from the
            # front; the attachment carries all of it.
            children.append(sd.v2.heading(tr(t"diagnostics-view-log-tail = Log tail"), level=3, priority=2))
            children.append(
                sd.v2.code("\n".join(report.log_tail), overflow=primitives.Truncate(keep="tail"), priority=-8)
            )
        children.append(sl.fields(*_summary_fields(report, matches)))
        children.append(sl.download(report_asset(report), label="", key="full-report"))
        return sl.stack(*children)

    async def _refresh_reports(self, event: sl.PressEvent) -> None:
        await event.acknowledge()
        await self._load_recent()

    async def _toggle_filter(self, event: sl.ActionEvent[Any]) -> None:
        await event.acknowledge()
        self.work_lost_only = not self.work_lost_only
        await self._load_recent()

    async def _confirm_clear(self, _event: sl.PressEvent) -> None:
        self.confirming_clear = True

    async def _clear(self, event: sp.TransitionEvent[sp.DecisionState]) -> None:
        if self._authorize_clear is None or not await self._authorize_clear():
            self.confirming_clear = False
            await event.source.notice(
                tr(t"diagnostics-clear-forbidden = You are no longer allowed to clear error reports.")
            )
            return
        self.cleared_count = await self._operations.clear_all(context=await self._context())
        self.confirming_clear = False
        self.complete(cast(sd.ActionEvent, event.source), self.cleared_count)

    async def _cancel_clear(self, _event: sp.TransitionEvent[sp.DecisionState]) -> None:
        self.confirming_clear = False


def report_attachment(report: ErrorReport) -> discord.File:
    """Bundle the traceback and the log tail, for reading outside Discord."""
    asset = report_asset(report)
    assert isinstance(asset.source, sl.document.InlineAsset)
    return discord.File(io.BytesIO(asset.source.data), filename=asset.name)


def report_asset(report: ErrorReport) -> sl.document.Asset:
    """Describe the full report as a portable inline text asset."""
    lines = [
        f"reference: {report.reference}",
        f"correlation_id: {report.correlation_id}",
        f"occurred_at: {report.occurred_at}",
        f"surface: {report.surface}",
        f"origin: {report.origin or '-'}",
        f"exception: {report.exception_type}",
        f"code: {report.error_code.value if report.error_code else '-'}",
        f"work_lost: {report.work_lost}",
        f"message: {report.message}",
        f"context: {dict(report.context)}",
        "",
        "traceback:",
        report.traceback,
        "",
        "log tail:",
        *report.log_tail,
    ]
    return sl.document.Asset(
        key="full-report",
        name=f"error-{report.reference}.txt",
        media_type="text/plain",
        source=sl.document.InlineAsset("\n".join(lines).encode()),
    )


def _summary_fields(report: ErrorReport, matches: int) -> list[sl.semantic.Field]:
    entries = [
        sl.field(
            tr(t"diagnostics-view-when = When"),
            sl.text.Text(t"{report.occurred_at.to_stdlib()}"),
        ),
        sl.field(tr(t"diagnostics-view-where = Where"), sl.text.Text(t"{report.surface} — {report.origin or '—'}")),
        sl.field(tr(t"diagnostics-view-exception = Exception"), sl.md(t"{report.exception_type}")),
    ]
    if report.work_lost:
        entries.append(
            sl.field(
                tr(t"diagnostics-view-work-lost = Work lost"),
                tr(t"diagnostics-abandoned-job-note = This job was abandoned; nothing will retry it."),
            )
        )
    if matches > 1:
        count = matches
        entries.append(
            sl.field(
                tr(t"diagnostics-view-ambiguous = Ambiguous"),
                md_tr(
                    t"diagnostics-shared-reference-note = {count} reports match this reference; this is the newest.",
                ),
            )
        )
    return entries


def _list_line(report: ErrorReport) -> sl.TextLike:
    marker = ":warning: " if report.work_lost else ""
    return sl.md(t"{marker}`{report.reference}` — {report.exception_type} in {report.origin or report.surface}")
