"""Moderators work through members' reports, one build or record and kind at a time, oldest first."""

from collections.abc import Callable
from typing import Any, Self, cast, override

import discord

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.accounts.identity import ensure_account
from squid.bot.actors import invocation_context
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_label
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.category_change import BuildCategoryEditor
from squid.bot.ui import tr, truncate_display_text
from squid.bot.utils.permissions import Grants
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import ActingContext
from squid.core.builds.models import Build
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECLASSIFY, REPORT_LIST, REPORT_RESOLVE
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.reports.application import CatalogueReports, ReportCase
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid_i18n import Text, md_tr, timestamp_text
from squid_ui.content.text import mention
from squid_ui.ext.discord import ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

type _Node = ui.LayoutNode[ComponentsV2Target, AppRequest]

# Keep the case overview short. Longer notes and larger groups have a separate reader.
_SHOWN_REPORTS = 4
_NOTE_LENGTH = 300


class _CaseSource:
    """One open case per batch, at an offset into the moderator's visible queue.

    Deciding a case closes it, so the next case slides into the same offset. After the
    last case, the one before it is shown.
    """

    capabilities = ui.sources.SourceCapabilities(backward=True, offsets=True)

    def __init__(self, reports: Callable[[], CatalogueReports]) -> None:
        self._reports = reports

    async def fetch(self, position: ui.sources.Position, fetch_size: int) -> ui.sources.Batch[ReportCase]:
        offset = position.offset
        case, more = await self._reports().inbox_case(offset)
        if case is None and offset > 0:
            offset -= 1
            case, more = await self._reports().inbox_case(offset)
        return ui.sources.Batch(
            ui.sources.Position(offset=offset),
            (case,) if case is not None else (),
            previous=ui.sources.Position(offset=offset - 1) if offset else None,
            next=ui.sources.Position(offset=offset + 1) if more else None,
        )


class ReportInboxScreen(Screen[None, Any, RedstoneSquid]):
    """Decide one group of open reports, then move on to the next.

    Reading a case's full reports is a step with its own Back.
    """

    policy = ResponseSpec(audience="personal", timeout=900)
    reading_reports: bool = ui.state(False)

    def __init__(
        self,
        client: RedstoneSquid,
        context: ActingContext,
        grants: Grants,
        site_url: str | None = None,
    ) -> None:
        self.client = client
        self.context = context
        self.grants = grants
        self.site_url = site_url
        """The public catalogue, to link reported records to their pages."""
        self.navigation = widgets.Navigation()
        self.cases = widgets.BrowseSession[ReportCase](
            _CaseSource(self._reports),
            identity=lambda case: f"{case.group.kind}-{case.group.build_id or case.group.record_id}",
            pagination=ui.pages.auto(size=1),
        )

    def _reports(self) -> CatalogueReports:
        # The inbox acts as its opener, whoever presses later.
        return self.client.open(self.context).catalogue_reports

    @property
    def case(self) -> ReportCase | None:
        snapshot = self.cases.snapshot
        items = snapshot.loaded.batch.items if snapshot is not None else ()
        return items[0] if items else None

    @router.route("/reports")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        await ensure_account(request)
        context = invocation_context().with_actor(await request.client.actors.resolve(request, refresh=True))
        await request.client.open(context).permissions.require(context.effective, REPORT_LIST)
        return cls(
            request.client,
            context,
            await Grants.load(request, REPORT_RESOLVE, BUILD_SUBMISSION_RECLASSIFY),
            request.client.notification_site_url,
        )

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        heading = tr(t"report-inbox-heading = Reports")
        controls = self.cases.controls(key="cases")
        if controls.loaded is None:
            return ScreenFrame(title=heading, body=controls.feedback() or None)
        if (case := self.case) is None:
            return ScreenFrame(title=heading, body=ui.paragraph(tr(t"report-inbox-empty = No reports are waiting.")))
        group, build, record = case.group, case.build, case.record
        nodes: list[_Node] = []
        if build is not None:
            title = build_label(build, formal=True).resolve()
            nodes.append(ui.heading(tr(t"report-inbox-build = {title}"), level=3))
            nodes.append(ui.paragraph(_summary(group)))
        else:
            assert record is not None
            nodes += _record_summary(group, record)
        if self.reading_reports:
            nodes.append(
                ui.bullets(
                    *(line for report in group.reports for line in self._full_report(report)),
                    page_size=_SHOWN_REPORTS,
                    key=f"reports-{group.kind}-{group.build_id or group.record_id}",
                )
            )
            return ScreenFrame(title=heading, body=nodes)
        shown = group.reports[:_SHOWN_REPORTS]
        nodes.append(
            ui.paragraph(
                Text.join(
                    "\n",
                    [self._line(report, truncate_display_text(report.note or "", _NOTE_LENGTH)) for report in shown],
                )
            )
        )
        if (hidden := len(group.reports) - _SHOWN_REPORTS) > 0:
            nodes.append(ui.paragraph(tr(t"report-inbox-more = …and {hidden} more.")))
        if hidden > 0 or any(len(report.note or "") > _NOTE_LENGTH for report in shown):
            nodes.append(
                ui.action_row(
                    ui.action(
                        tr(t"report-inbox-read-reports = Read full reports"), self._read_reports, key="read-reports"
                    )
                )
            )
        nodes.append(self._decisions(group, build) if build is not None else self._record_decisions(record))
        if steps := controls.page_steps():
            nodes.append(ui.action_row(*steps, key="paging"))
        nodes.extend(controls.feedback())
        return ScreenFrame(title=heading, body=nodes)

    def _decisions(self, group: ReportGroup, build: Build) -> _Node:
        assert build.id is not None
        resolves = REPORT_RESOLVE in self.grants
        take_down = ui.forms.FormSpec(
            tr(t"report-inbox-take-down-title = Take this build down"),
            (
                ui.forms.TextAreaField(
                    key="reason",
                    label=tr(t"report-inbox-take-down-reason = Reason for its maintainers"),
                    required=False,
                    maximum=2000,
                ),
            ),
        )
        return ui.actions(
            resolves
            and group.kind is ReportKind.INVALID
            and ui.form_trigger(
                tr(t"report-inbox-take-down = Take down"),
                take_down,
                key="take-down",
                on_submit=self._take_down,
                tone=ui.Tone.DANGER,
            ),
            resolves
            and group.kind is ReportKind.WRONG_CATEGORY
            and BUILD_SUBMISSION_RECLASSIFY in self.grants
            and ui.routed_action(
                tr(t"report-inbox-change-category = Change build kind"),
                BuildCategoryEditor.open.custom_id(build_id=build.id),
                key="change-category",
            ),
            resolves
            and group.kind is not ReportKind.INVALID
            and ui.action(tr(t"report-inbox-fixed = Mark fixed"), self._fixed, key="fixed", tone=ui.Tone.SUCCESS),
            resolves and ui.action(tr(t"report-inbox-dismiss = Dismiss"), self._dismiss, key="dismiss"),
            ui.routed_action(
                tr(t"report-inbox-open-build = Open build"),
                BuildBrowseScreen.open_detail.custom_id(build_id=build.id),
                key="open-build",
            ),
            key="decisions",
            overflow="wrap",
        )

    def _record_decisions(self, record: PublicRecordDetail | None) -> _Node:
        assert record is not None
        resolves = REPORT_RESOLVE in self.grants
        return ui.actions(
            resolves
            and ui.action(tr(t"report-inbox-fixed = Mark fixed"), self._fixed, key="fixed", tone=ui.Tone.SUCCESS),
            resolves and ui.action(tr(t"report-inbox-dismiss = Dismiss"), self._dismiss, key="dismiss"),
            self.site_url is not None
            and ui.link(
                tr(t"report-inbox-open-record = Open record"),
                f"{self.site_url}/records/{record.edition.lower()}/{record.record_id}",
                key="open-record",
            ),
            key="decisions",
            overflow="wrap",
        )

    async def _read_reports(self, _event: ui.PressEvent) -> None:
        self.reading_reports = True
        self.navigation.enter(self, scope=(), is_open=lambda: self.reading_reports, close=self._close_reports)

    def _close_reports(self) -> None:
        self.reading_reports = False

    def _full_report(self, report: CatalogueReport) -> tuple[Text, ...]:
        # Escaped user punctuation can double a 2000-character note and exhaust a Discord message.
        note = report.note or ""
        if len(discord.utils.escape_markdown(note, ignore_links=False)) > 3000:
            return self._line(report, note[:1000]), Text(note[1000:])
        return (self._line(report, note),)

    def _line(self, report: CatalogueReport, note: str) -> Text:
        assert self.case is not None
        account = self.case.reporter(report)
        identity = account.most_recent_identity_for(IdentityProvider.DISCORD) if account is not None else None
        if account is None:
            # Signed-out reports and reports by deleted accounts both have no reporter.
            reporter = tr(t"report-inbox-anonymous-reporter = someone anonymous")
        elif identity is not None and identity.discord_id is not None:
            reporter = mention(identity.discord_id)
        else:
            reporter = tr(t"report-inbox-unknown-reporter = a member without Discord")
        when = timestamp_text(report.created_at.to_stdlib(), style="R")
        category = report.category.value if report.category is not None else ""
        match bool(category), bool(note):
            case True, True:
                return md_tr(t"report-inbox-line-category-note = **{category}**: {note} — {reporter}, {when}")
            case True, False:
                return md_tr(t"report-inbox-line-category = **{category}** — {reporter}, {when}")
            case False, True:
                return md_tr(t"report-inbox-line-note = {note} — {reporter}, {when}")
            case _:
                return md_tr(t"report-inbox-line = No details — {reporter}, {when}")

    async def _fixed(self, event: ui.PressEvent) -> None:
        await self._resolve(
            event, ReportStatus.ACTIONED, tr(t"report-inbox-fixed-done = Marked fixed and closed its reports.")
        )

    async def _dismiss(self, event: ui.PressEvent) -> None:
        await self._resolve(event, ReportStatus.DISMISSED, tr(t"report-inbox-dismissed = Dismissed."))

    async def _resolve(self, event: ui.ActionEvent[Any], status: ReportStatus, notice: Text) -> None:
        assert self.case is not None
        group = self.case.group
        if group.record_id is not None:
            await self._reports().resolve_record(group.record_id, status)
        else:
            assert group.build_id is not None
            await self._reports().resolve_build(group.build_id, group.kind, status)
        self.cases.refresh()
        await event.notice(notice)

    async def _take_down(self, event: ui.SubmitEvent[Any]) -> None:
        assert self.case is not None and self.case.group.build_id is not None
        await self._reports().take_down(self.case.group.build_id, cast(str | None, event.values.get("reason")))
        self.cases.refresh()
        await event.notice(
            tr(t"report-inbox-taken-down = Taken down. Its maintainers were told, and its reports are closed.")
        )


def _record_summary(group: ReportGroup, record: PublicRecordDetail) -> list[_Node]:
    """The record's formal name, how often it was reported, and who holds it now, one holder per line."""
    formal = record.catalogue_name.formal
    title = formal.first_line
    nodes: list[_Node] = [ui.heading(tr(t"report-inbox-record = {title}"), level=3)]
    if (subtitle := formal.second_line) is not None:
        nodes.append(ui.paragraph(tr(t"report-inbox-record-subtitle = {subtitle}")))
    nodes.append(ui.paragraph(_summary(group)))
    if record.holder_builds:
        lines = []
        for build in record.holder_builds:
            holder = build.catalogue_name.inline
            lines.append(tr(t"report-inbox-holder = Held by {holder}"))
        nodes.append(ui.paragraph(Text.join("\n", lines)))
    return nodes


def _summary(group: ReportGroup) -> Text:
    count = len(group.reports)
    match group.kind:
        case ReportKind.INCORRECT_DATA:
            return tr(t"""
                report-inbox-incorrect-data = {{ $count ->
                    [one] Incorrect data, reported once
                   *[other] Incorrect data, reported {count} times
                }}
            """)
        case ReportKind.WRONG_CATEGORY:
            return tr(t"""
                report-inbox-wrong-category = {{ $count ->
                    [one] Wrong build kind, reported once
                   *[other] Wrong build kind, reported {count} times
                }}
            """)
        case ReportKind.INVALID:
            return tr(t"""
                report-inbox-invalid = {{ $count ->
                    [one] Not a real build, reported once
                   *[other] Not a real build, reported {count} times
                }}
            """)
        case ReportKind.BETTER_BUILD:
            return tr(t"""
                report-inbox-better-build = {{ $count ->
                    [one] Another build should hold this, reported once
                   *[other] Another build should hold this, reported {count} times
                }}
            """)
