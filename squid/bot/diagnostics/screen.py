"""Browse stored error reports and download complete traceback and log attachments.

The mounted screen owns reader access and expiry. Periodic checks compare the
recent report IDs and offer refresh without replacing the report being read.
"""

import dataclasses
import re
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.diagnostics.refresh import ErrorReportRefresh
from squid.bot.ui import CHROME, tr
from squid.core.diagnostics.domain import EVERY_REPORT, ErrorReportFilters
from squid.core.diagnostics.models import ErrorReport
from squid.core.pagination import Page
from squid_i18n import md_tr
from squid_ui.ext.discord import Private, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

SESSION_SECONDS = 300
RECENT_LIMIT = 100
_LOG_CHARACTERS = 4000
_TRACEBACK_CHARACTERS = 20_000


# The line naming an exception, which an exception group prefixes with "| ".
_EXCEPTION_LINE = re.compile(r"^(?: *\| )?[A-Za-z_][\w.]*(?::.*)?$", re.MULTILINE)
# Either log format: "[time] [LEVEL] ..." or JSON.
_PROBLEM_LINE = re.compile(
    r'^(?:\[[^\]\n]*\] \[|.*"level(?:name)?": ")(?:(?P<warning>WARNING)|ERROR|CRITICAL)\b.*$', re.MULTILINE
)


def _color_problems(content: str, pattern: re.Pattern[str]) -> ui.TextLike:
    """Colour matching lines red, or yellow for a warning."""
    parts: list[ui.TextLike] = []
    end = 0
    for match in pattern.finditer(content):
        color = ui.TextColor.YELLOW if match.groupdict().get("warning") else ui.TextColor.RED
        parts += (content[end : match.start()], ui.colored(match[0], color))
        end = match.end()
    return ui.text.Text.join("", (*parts, content[end:]))


class ErrorReportOperations(Protocol):
    """Service operations required by the live diagnostics screen."""

    async def lookup(self, reference: str, *, prefix: bool = False) -> tuple[ErrorReport, int]: ...

    async def recent(self, *, page_size: int = 20, filters: ErrorReportFilters = EVERY_REPORT) -> Page[ErrorReport]: ...

    async def clear_all(self) -> int: ...


def _traceback_footer(ctx: ui.LayoutContext) -> ui.TextLike:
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


class _ReportUpdates(ui.Component[ComponentsV2Target, Request]):
    """Check for report changes without replacing the browser the reader is using."""

    def __init__(
        self,
        open_reports: Callable[[], Awaitable[ErrorReportOperations]],
        shown: tuple[ErrorReport, ...],
        *,
        work_lost_only: bool,
        refresh: Callable[[ui.PressEvent], Awaitable[None]],
        list_actions: Callable[[], tuple[_ListAction, ...]],
    ) -> None:
        self._open_reports = open_reports
        self._shown = tuple(report.id for report in shown)
        self._work_lost_only = work_lost_only
        self._refresh = refresh
        self._list_actions = list_actions
        self._monitor = self.own(ErrorReportRefresh(self._check))

    async def _check(self) -> bool:
        reports = await self._open_reports()
        page = await reports.recent(
            page_size=RECENT_LIMIT,
            filters=ErrorReportFilters(work_lost_only=self._work_lost_only),
        )
        return tuple(report.id for report in page.items) != self._shown

    @override
    def render(self) -> list[ui.LayoutNode[ComponentsV2Target, Request]]:
        status = self._monitor.changes.status
        changed = (
            status.value
            if isinstance(status, ui.resources.Ready)
            else (status.previous.value if status.previous is not None else False)
        )
        nodes: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
        if isinstance(status, ui.resources.Failed):
            nodes.append(
                ui.note(
                    tr(t"diagnostics-update-check-failed = Could not check for updates. You can still refresh reports.")
                )
            )
        elif changed:
            nodes.append(
                ui.note(tr(t"diagnostics-report-list-stale = The report list has changed. Refresh when you are ready."))
            )
        # Keep manual refresh available even when the automatic check failed.
        nodes.append(
            ui.actions(
                ui.action(
                    tr(t"diagnostics-view-refresh-reports = Refresh reports"),
                    self._refresh,
                    key="refresh",
                    tone=ui.Tone.INFO if isinstance(status, ui.resources.Ready) and changed else ui.Tone.NEUTRAL,
                ),
                *self._list_actions(),
                key="report-updates",
                overflow="menu",
            )
        )
        return nodes


type _ListAction = ui.semantic.Action | ui.semantic.Toggle


@dataclasses.dataclass(frozen=True, slots=True)
class _ReportDetail(ui.StatelessComponent[ComponentsV2Target, Request]):
    """Show the same report from the browser or a reference lookup."""

    report: ErrorReport
    matches: int = 1

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        report = self.report
        identifier = ui.inline_code(report.correlation_id)
        traceback = report.traceback.strip()
        if len(traceback) > _TRACEBACK_CHARACTERS:
            # Much longer ones cannot be paged. The attachment carries all of it.
            traceback = "...\n" + traceback[-_TRACEBACK_CHARACTERS:].lstrip("\n")
        traceback_text = (
            _color_problems(traceback, _EXCEPTION_LINE)
            if traceback
            else tr(t"diagnostics-view-no-traceback-was-recorded = No traceback was recorded.")
        )
        children: list[ui.LayoutNode[ComponentsV2Target, Request]] = [
            ui.heading(md_tr(t"diagnostics-view-error = Error {identifier}")),
            # Opens at the end because the failing frame is the last one.
            ui.code(traceback_text).paged(key="traceback", page=-1, footer=_traceback_footer),
        ]
        if report.log_tail:
            # The run-up to the failure: its last lines matter most, so it trims from the
            # front; the attachment carries all of it. Colouring and fitting a tail of hundreds
            # of kilobytes would fail, so only as much as a message could hold is passed on.
            children.append(
                ui.heading(
                    tr(t"diagnostics-view-log-tail = Log tail"), level=3, importance=ui.adaptations.Importance.NORMAL
                )
            )
            children.append(
                ui.code(
                    _color_problems("\n".join(report.log_tail)[-_LOG_CHARACTERS:], _PROBLEM_LINE),
                    importance=ui.adaptations.Importance.LOW,
                )
                .truncate(keep="tail")
                # The log repeats on every traceback page, so leave most of the message to the traceback.
                .budget(prefer=1000)
            )
        children.append(ui.fields(*self._summary_fields()))
        children.append(ui.download(report_asset(report), label="", key="full-report"))
        return ui.stack(*children)

    def _summary_fields(self) -> list[ui.semantic.Field]:
        report = self.report
        entries = [
            ui.field(
                tr(t"diagnostics-view-when = When"),
                ui.text.Text(t"{report.occurred_at.to_stdlib()}"),
            ),
            ui.field(
                tr(t"diagnostics-view-trigger = Trigger"),
                ui.text.Text(t"{report.origin} ({report.surface})" if report.origin else report.surface),
            ),
        ]
        if control := report.context.get("control"):
            entries.append(ui.field(tr(t"diagnostics-view-control = Control"), ui.text.Text(str(control))))
        if (link := _discord_link(report)) is not None:
            entries.append(ui.field(tr(t"diagnostics-view-message = Message"), ui.text.Text(link)))
        if report.failed_at:
            entries.append(
                ui.field(tr(t"diagnostics-view-failed-at = Failed at"), ui.inline_code(report.failed_at)),
            )
        entries.append(ui.field(tr(t"diagnostics-view-exception = Exception"), ui.md(t"{report.exception_type}")))
        if report.release:
            entries.append(ui.field(tr(t"diagnostics-view-release = Release"), ui.inline_code(report.release[:9])))
        if report.work_lost:
            entries.append(
                ui.field(
                    tr(t"diagnostics-view-work-lost = Work lost"),
                    tr(t"diagnostics-abandoned-job-note = This job was abandoned; nothing will retry it."),
                )
            )
        if self.matches > 1:
            count = self.matches
            entries.append(
                ui.field(
                    tr(t"diagnostics-view-ambiguous = Ambiguous"),
                    md_tr(
                        t"diagnostics-shared-reference-note = {count} reports match this reference; this is the newest.",
                    ),
                )
            )
        return entries


class ErrorReportScreen(Screen[int]):
    """Browse reports and complete with the number removed when clearing them."""

    policy = ResponseSpec(
        nav=ui.nav.jump,
        timeout=SESSION_SECONDS,
        audience=Private(
            tr(
                t"diagnostics-path-privacy-warning = An error report names "
                t"internal paths, so it is never posted in a channel."
            )
        ),
        chrome=ERROR_CHROME,
        session=SessionSpec("errors"),
        # The report monitor checks for new errors in the background; its notice needs a redraw.
        live_updates=True,
    )

    work_lost_only: bool = ui.state(False)
    cleared_count: int | None = ui.state(None)
    _clear_decision: widgets.ComponentDriver[widgets.DecisionState, ComponentsV2Target, Request] | None = ui.state(
        None, opaque=True
    )
    _reports: tuple[ErrorReport, ...] = ui.state((), opaque=True)
    _updates: _ReportUpdates | None = ui.state(None, opaque=True)
    _browser: widgets.Browser[ErrorReport, ComponentsV2Target, Request] | None = ui.state(None, opaque=True)

    def __init__(
        self,
        open_reports: Callable[[], Awaitable[ErrorReportOperations]],
        *,
        reference: str | None = None,
        can_clear: bool = False,
        authorize_clear: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        self._open_reports = open_reports
        self._reference = reference
        self._can_clear = can_clear
        self._authorize_clear = authorize_clear
        self._detail: ErrorReport | None = None
        self._matches = 1

    @override
    async def on_load(self) -> None:
        """Load a requested reference or the recent-report list when the screen mounts."""
        if self._reference is not None:
            reports = await self._open_reports()
            self._detail, self._matches = await reports.lookup(self._reference, prefix=True)
            return
        await self._load_recent()

    async def _load_recent(self) -> None:
        reports = await self._open_reports()
        page = await reports.recent(
            page_size=RECENT_LIMIT,
            filters=ErrorReportFilters(work_lost_only=self.work_lost_only),
        )
        self._reports = page.items
        self._updates = _ReportUpdates(
            self._open_reports,
            self._reports,
            work_lost_only=self.work_lost_only,
            refresh=self._refresh_reports,
            list_actions=self._list_actions,
        )
        self._browser = widgets.Browser(
            ui.sources.ListSource(self._reports),
            key="error-reports",
            identity=lambda report: str(report.id),
            label=lambda report: report.reference,
            summary=_list_line,
            detail=_ReportDetail,
            pagination=ui.pages.auto(size=10),
            title=tr(t"diagnostics-view-recent-errors = Recent errors"),
            empty=tr(t"diagnostics-no-recent-errors = Nothing has failed within the retention window."),
            chronology=ui.sources.Chronology.NEWEST_FIRST,
        )

    @property
    def reports(self) -> tuple[ErrorReport, ...]:
        """The reports the list offers."""
        return self._reports

    @override
    def render(self) -> ui.Document[ComponentsV2Target, Request]:
        if self.cleared_count is not None:
            count = self.cleared_count
            return ui.Document(
                (
                    ui.section(
                        ui.paragraph(
                            md_tr(
                                t"diagnostics-view-deleted-stored-error-reports = Deleted {count} stored error reports.",
                            )
                        ),
                        title=ui.heading(tr(t"diagnostics-view-errors-cleared = Errors cleared")),
                    ),
                )
            )
        if self._clear_decision is not None:
            return ui.Document((self._clear_decision,))
        if self._detail is not None:
            return ui.Document((_ReportDetail(self._detail, self._matches),))
        if self._browser is None:
            return ui.Document((ui.status(tr(t"diagnostics-view-loading-error-reports = Loading error reports.")),))
        assert self._updates is not None
        return ui.Document((self._browser, self._updates))

    def _list_actions(self) -> tuple[_ListAction, ...]:
        filter_toggle = ui.toggle(
            tr(t"diagnostics-view-work-lost-only = Work lost only"),
            key="filter",
            on=self.work_lost_only,
            on_change=self._toggle_filter,
        )
        if not self._can_clear:
            return (filter_toggle,)
        return (
            filter_toggle,
            ui.action(
                tr(t"diagnostics-view-clear-all = Clear all"), self._confirm_clear, key="clear", tone=ui.Tone.DANGER
            ),
        )

    async def _refresh_reports(self, event: ui.PressEvent) -> None:
        await event.acknowledge()
        await self._load_recent()

    async def _toggle_filter(self, event: ui.ActionEvent[Any]) -> None:
        await event.acknowledge()
        self.work_lost_only = not self.work_lost_only
        await self._load_recent()

    async def _confirm_clear(self, _event: ui.PressEvent) -> None:
        prompt: ui.LayoutNode[ComponentsV2Target, Request] = ui.section(
            ui.paragraph(
                tr(t"diagnostics-delete-warning = This permanently deletes reports that have not expired yet.")
            ),
            title=ui.heading(tr(t"diagnostics-view-clear-every-error-report = Clear every error report?")),
        )
        self._clear_decision = widgets.confirm(
            prompt,
            key="clear-errors",
            on_confirm=self._clear,
            on_cancel=self._cancel_clear,
            confirm_label=tr(t"diagnostics-view-delete-reports = Delete reports"),
        )

    async def _clear(self, event: widgets.TransitionEvent[widgets.DecisionState, Request]) -> None:
        if self._authorize_clear is None or not await self._authorize_clear():
            self._clear_decision = None
            await event.source.notice(
                tr(t"diagnostics-clear-forbidden = You are no longer allowed to clear error reports.")
            )
            return
        reports = await self._open_reports()
        self.cleared_count = await reports.clear_all()
        self._clear_decision = None
        self.complete(event.source, self.cleared_count)

    async def _cancel_clear(self, _event: widgets.TransitionEvent[widgets.DecisionState, Request]) -> None:
        self._clear_decision = None


def _discord_link(report: ErrorReport) -> str | None:
    """Link to the message or channel the failure came from. DMs open only for their members."""
    guild, channel, message = (report.context.get(key) for key in ("guild_id", "channel_id", "message_id"))
    if not guild or not channel:
        return None
    return f"https://discord.com/channels/{guild}/{channel}" + (f"/{message}" if message else "")


def report_asset(report: ErrorReport) -> ui.assets.Asset:
    """Describe the full report as a portable inline text asset."""
    lines = [
        f"reference: {report.reference}",
        f"correlation_id: {report.correlation_id}",
        f"occurred_at: {report.occurred_at}",
        f"surface: {report.surface}",
        f"origin: {report.origin or '-'}",
        f"failed_at: {report.failed_at or '-'}",
        f"release: {report.release or '-'}",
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
    return ui.assets.Asset(
        key="full-report",
        name=f"error-{report.reference}.txt",
        media_type="text/plain",
        source=ui.assets.InlineAsset("\n".join(lines).encode()),
    )


def _list_line(report: ErrorReport) -> ui.TextLike:
    marker = ":warning: " if report.work_lost else ""
    # The function adds little beside the line, and the row is narrow.
    location = f" at {report.failed_at.partition(' in ')[0]}" if report.failed_at else ""
    return ui.md(
        t"{marker}`{report.reference}` — {report.exception_type} in {report.origin or report.surface}{location}"
    )
