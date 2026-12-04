"""Moderators work through members' reports, one build and kind at a time, oldest first."""

from collections.abc import Mapping
from typing import Any, Self, cast, override

import discord

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_label import build_label
from squid.bot.routes import AppRequest, AppRoutes
from squid.bot.submission.ui.category_change import BuildCategoryEditor
from squid.bot.ui import tr
from squid.bot.utils.permissions import Grants
from squid.core.accounts.application.services import AccountService
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext
from squid.core.builds.application import BuildQueryService
from squid.core.builds.models import Build
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECLASSIFY, REPORT_LIST, REPORT_RESOLVE
from squid.core.reports.application import CatalogueReports
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid_i18n import Text, md_tr
from squid_ui.content.text import mention
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

type _Node = sl.LayoutNode[ComponentsV2Target, AppRequest]

# A group can hold many reports; show the oldest few in full and count the rest.
_SHOWN_REPORTS = 8
_NOTE_LENGTH = 300


class ReportInboxScreen(sd.Screen[None, Any, RedstoneSquid]):
    """Decide one group of open reports, then move on to the next.

    Deciding a group closes it, so the next group slides into the same position.
    """

    policy = sd.ResponseSpec(audience="personal", timeout=900)
    position: int = sl.state(0)
    group: ReportGroup | None = sl.state(opaque=True)
    build: Build | None = sl.state(opaque=True)
    reporters: Mapping[int, Account] = sl.state(opaque=True)
    has_next: bool = sl.state(False)
    notice: Text | None = sl.state(None)

    def __init__(
        self,
        reports: CatalogueReports,
        builds: BuildQueryService,
        accounts: AccountService,
        context: ActingContext,
        grants: Grants,
    ) -> None:
        self.reports = reports
        self.builds = builds
        self.accounts = accounts
        self.context = context
        self.grants = grants
        self.group = None
        self.build = None
        self.reporters = {}

    @router.route("/reports")
    @classmethod
    async def open(cls, request: AppRequest) -> Self:
        services = request.client.services
        await ensure_account(request, services.accounts)
        context = ActingContext.for_actor(await request.client.actors.resolve(request, refresh=True))
        await services.permissions.require(context.effective, REPORT_LIST)
        screen = cls(
            services.catalogue_reports,
            services.build_queries,
            services.accounts,
            context,
            await Grants.load(request, REPORT_RESOLVE, BUILD_SUBMISSION_RECLASSIFY),
        )
        await screen._load()
        return screen

    @override
    def render(self) -> tuple[_Node, ...]:
        heading = sl.heading(tr(t"report-inbox-heading = Reports"))
        if self.group is None or self.build is None:
            nodes: list[_Node] = [heading]
            if self.notice is not None:
                nodes.append(sl.status(self.notice, tone=sl.Tone.SUCCESS))
            nodes.append(sl.paragraph(tr(t"report-inbox-empty = No reports are waiting.")))
            return tuple(nodes)
        group, build = self.group, self.build
        title = build_label(build, formal=True).resolve()
        nodes = [
            heading,
            sl.heading(tr(t"report-inbox-build = {title}"), level=3),
            sl.paragraph(_summary(group)),
            sl.paragraph(Text.join("\n", [self._line(report) for report in group.reports[:_SHOWN_REPORTS]])),
        ]
        if (hidden := len(group.reports) - _SHOWN_REPORTS) > 0:
            nodes.append(sl.paragraph(tr(t"report-inbox-more = …and {hidden} more.")))
        if self.notice is not None:
            nodes.append(sl.status(self.notice, tone=sl.Tone.SUCCESS))
        nodes.append(self._decisions(group, build))
        if self.position > 0 or self.has_next:
            nodes.append(self._paging())
        return tuple(nodes)

    def _paging(self) -> _Node:
        return sl.action_row(
            sl.action(
                tr(t"report-inbox-previous = Previous"),
                self._previous,
                key="previous",
                available=self.position > 0,
            ),
            sl.action(tr(t"report-inbox-next = Next"), self._next, key="next", available=self.has_next),
            key="paging",
        )

    def _decisions(self, group: ReportGroup, build: Build) -> _Node:
        assert build.id is not None
        resolves = REPORT_RESOLVE in self.grants
        take_down = sl.forms.FormSpec(
            tr(t"report-inbox-take-down-title = Take this build down"),
            (
                sl.forms.TextAreaField(
                    key="reason",
                    label=tr(t"report-inbox-take-down-reason = Reason for its maintainers"),
                    required=False,
                    maximum=2000,
                ),
            ),
        )
        return sl.actions(
            resolves
            and group.kind is ReportKind.INVALID
            and sl.form_trigger(
                tr(t"report-inbox-take-down = Take down"),
                take_down,
                key="take-down",
                on_submit=self._take_down,
                tone=sl.Tone.DANGER,
            ),
            resolves
            and group.kind is ReportKind.WRONG_CATEGORY
            and BUILD_SUBMISSION_RECLASSIFY in self.grants
            and sl.routed_action(
                tr(t"report-inbox-change-category = Change category"),
                BuildCategoryEditor.open.custom_id(build_id=build.id),
                key="change-category",
            ),
            resolves
            and group.kind is not ReportKind.INVALID
            and sl.action(tr(t"report-inbox-fixed = Mark fixed"), self._fixed, key="fixed", tone=sl.Tone.SUCCESS),
            resolves and sl.action(tr(t"report-inbox-dismiss = Dismiss"), self._dismiss, key="dismiss"),
            sl.routed_action(
                tr(t"report-inbox-open-build = Open build"),
                BuildBrowseScreen.open_detail.custom_id(build_id=build.id),
                key="open-build",
            ),
            key="decisions",
            overflow="wrap",
        )

    def _line(self, report: CatalogueReport) -> Text:
        account = self.reporters.get(report.reporter_id) if report.reporter_id is not None else None
        identity = account.most_recent_identity_for(IdentityProvider.DISCORD) if account is not None else None
        reporter = (
            mention(identity.discord_id)
            if identity is not None and identity.discord_id is not None
            else tr(t"report-inbox-unknown-reporter = a former member")
        )
        when = sl.md(discord.utils.format_dt(report.created_at.to_stdlib(), style="R"))
        note = report.note or ""
        if len(note) > _NOTE_LENGTH:
            note = note[: _NOTE_LENGTH - 1] + "…"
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

    async def _load(self) -> None:
        groups = await self.reports.open_groups(self.position, 2, context=self.context)
        if not groups and self.position > 0:
            self.position -= 1
            groups = await self.reports.open_groups(self.position, 2, context=self.context)
        self.group = groups[0] if groups else None
        self.has_next = len(groups) > 1
        if self.group is None:
            self.build = None
            return
        self.build = await self.builds.get(self.group.build_id, context=self.context)
        ids = [report.reporter_id for report in self.group.reports if report.reporter_id is not None]
        self.reporters = await self.accounts.get_accounts(ids)

    async def _previous(self, _event: sl.PressEvent) -> None:
        self.position -= 1
        self.notice = None
        await self._load()

    async def _next(self, _event: sl.PressEvent) -> None:
        self.position += 1
        self.notice = None
        await self._load()

    async def _fixed(self, _event: sl.PressEvent) -> None:
        await self._resolve(
            ReportStatus.ACTIONED, tr(t"report-inbox-fixed-done = Marked fixed and closed its reports.")
        )

    async def _dismiss(self, _event: sl.PressEvent) -> None:
        await self._resolve(ReportStatus.DISMISSED, tr(t"report-inbox-dismissed = Dismissed."))

    async def _resolve(self, status: ReportStatus, notice: Text) -> None:
        assert self.group is not None
        await self.reports.resolve(self.group.build_id, self.group.kind, status, context=self.context)
        self.notice = notice
        await self._load()

    async def _take_down(self, event: sl.SubmitEvent[Any]) -> None:
        assert self.group is not None
        await self.reports.take_down(
            self.group.build_id, cast(str | None, event.values.get("reason")), context=self.context
        )
        self.notice = tr(
            t"report-inbox-taken-down = Taken down. Its maintainers were told, and its reports are closed."
        )
        await self._load()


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
                    [one] Wrong category, reported once
                   *[other] Wrong category, reported {count} times
                }}
            """)
        case ReportKind.INVALID:
            return tr(t"""
                report-inbox-invalid = {{ $count ->
                    [one] Not a real build, reported once
                   *[other] Not a real build, reported {count} times
                }}
            """)
