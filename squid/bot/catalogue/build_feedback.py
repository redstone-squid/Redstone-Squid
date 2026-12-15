"""Report what is wrong with a published build, and say which releases it works in."""

from collections.abc import Awaitable, Callable, Iterator, Sequence
from typing import Any, Self, cast, override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.accounts.identity import ensure_account
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.build_detail import BuildView
from squid.bot.catalogue.build_label import build_label
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr
from squid.core.builds.application import BuildQueryService
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.domain.compatibility import PendingVersionResults
from squid.core.builds.models import Build
from squid.core.reports.domain import ReportKind
from squid.runtime import BotApplication
from squid_i18n import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()

type _Node = sl.LayoutNode[ComponentsV2Target, AppRequest]


type Acting = Callable[[], Awaitable[BotApplication]]
"""Open the application acting as the screen's opener."""


def feedback_actions(view: BuildView) -> Iterator[sl.semantic.RoutedAction]:
    if not (view.approved and view.expanded):
        return
    yield sl.routed_action(
        tr(t"build-post-versions = Versions"),
        BuildVersionsScreen.open.custom_id(build_id=view.id),
        key="versions",
    )
    yield sl.routed_action(
        tr(t"build-post-report = Report"),
        BuildReportScreen.open.custom_id(build_id=view.id),
        key="report",
    )


def _acting(request: AppRequest) -> Acting:
    """Act as the opener, creating their account on first use. Personal screens have no other presser."""

    async def resolve() -> BotApplication:
        await ensure_account(request)
        return request.client.application_for(await request.client.actors.resolve(request, refresh=True))

    return resolve


async def _approved(queries: BuildQueryService, build_id: int) -> Build:
    build = await queries.get(build_id)
    if build is None or build.submission_status is not BuildStatus.APPROVED:
        raise ScreenUnavailable(tr(t"navigation-build-unavailable = That build is unavailable."))
    return build


class BuildReportScreen(sd.Screen[None, Any, RedstoneSquid]):
    """Report a published build as wrong, opened from its post or catalogue page."""

    policy = sd.ResponseSpec(audience="personal", timeout=600)
    sent: bool = sl.state(False)

    def __init__(self, build: Build, acting: Acting) -> None:
        self.build = build
        self.acting = acting

    @router.route("/builds/{build_id}/report")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        return cls(await _approved(request.client.current_application().build_queries, build_id), _acting(request))

    @override
    def render(self) -> tuple[_Node, ...]:
        if self.sent:
            return (
                sl.status(
                    tr(t"build-report-sent = Thanks. Moderators will look at your report."), tone=sl.Tone.SUCCESS
                ),
            )
        title = build_label(self.build).resolve()
        note = sl.forms.TextAreaField(
            key="note",
            label=tr(t"build-report-note = Anything moderators should know?"),
            required=False,
            maximum=2000,
        )
        data = sl.forms.FormSpec(
            tr(t"build-report-incorrect-data-title = Report incorrect data"),
            (
                sl.forms.TextAreaField(
                    key="note",
                    label=tr(t"build-report-what-is-wrong = What is wrong?"),
                    description=tr(t"build-report-what-is-wrong-help = For example: the door is 3x3, not 2x2."),
                    maximum=2000,
                ),
            ),
        )
        category = sl.forms.FormSpec(
            tr(t"build-report-wrong-category-title = Report the wrong build kind"),
            (
                sl.forms.ChoiceField[BuildCategory](
                    key="category",
                    label=tr(t"build-report-category = Which build kind does it belong to?"),
                    options=tuple(
                        sl.forms.ChoiceOption(c.value, c.value, c)
                        for c in BuildCategory
                        if c is not self.build.category
                    ),
                ),
                note,
            ),
        )
        invalid = sl.forms.FormSpec(tr(t"build-report-invalid-title = Report a build that isn't real"), (note,))
        return (
            sl.heading(tr(t"build-report-heading = Report {title}")),
            sl.paragraph(
                tr(
                    t"build-report-intro = What is wrong with this build? To say whether it works in a "
                    t"Minecraft release, use Versions instead."
                )
            ),
            sl.actions(
                sl.form_trigger(
                    tr(t"build-report-incorrect-data = Incorrect data"),
                    data,
                    key="incorrect-data",
                    on_submit=self._incorrect_data,
                ),
                sl.form_trigger(
                    tr(t"build-report-wrong-category = Wrong build kind"),
                    category,
                    key="wrong-category",
                    on_submit=self._wrong_category,
                ),
                sl.form_trigger(
                    tr(t"build-report-invalid = Not a real build"),
                    invalid,
                    key="invalid",
                    on_submit=self._invalid,
                    tone=sl.Tone.DANGER,
                ),
                key="report-kinds",
                overflow="wrap",
            ),
        )

    async def _incorrect_data(self, event: sl.SubmitEvent[Any]) -> None:
        await self._send(event, ReportKind.INCORRECT_DATA)

    async def _wrong_category(self, event: sl.SubmitEvent[Any]) -> None:
        await self._send(event, ReportKind.WRONG_CATEGORY, BuildCategory(str(event.values["category"])))

    async def _invalid(self, event: sl.SubmitEvent[Any]) -> None:
        await self._send(event, ReportKind.INVALID)

    async def _send(self, event: sl.SubmitEvent[Any], kind: ReportKind, category: BuildCategory | None = None) -> None:
        assert self.build.id is not None
        reports = (await self.acting()).catalogue_reports
        await reports.submit(self.build.id, kind, note=cast(str | None, event.values.get("note")), category=category)
        self.sent = True


class BuildVersionsScreen(sd.Screen[None, Any, RedstoneSquid]):
    """Which releases a published build works in, and members' results waiting for confirmation.

    Anyone may add a result. The build's maintainers and moderators also settle waiting results.
    """

    policy = sd.ResponseSpec(audience="personal", timeout=600)
    build: Build = sl.state(opaque=True)
    pending: Sequence[PendingVersionResults] = sl.state(opaque=True)
    deciding: str | None = sl.state(None)
    notice: Text | None = sl.state(None)

    def __init__(
        self,
        build: Build,
        pending: Sequence[PendingVersionResults],
        *,
        may_decide: bool,
        acting: Acting,
    ) -> None:
        self.build = build
        self.pending = pending
        self.may_decide = may_decide
        self.acting = acting

    @router.route("/builds/{build_id}/versions")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        application = request.client.current_application()
        build = await _approved(application.build_queries, build_id)
        may_decide = await application.build_compatibility.may_settle_reports(build_id)
        return cls(
            build,
            await application.build_compatibility.list_pending(build_id),
            may_decide=may_decide,
            acting=_acting(request),
        )

    @override
    def render(self) -> tuple[_Node, ...]:
        title = build_label(self.build).resolve()
        catalogue = self.build.release_catalogue
        works = ", ".join(map(str, catalogue.ranges(self.build.effective_version_names or ())))
        fails = ", ".join(
            map(
                str,
                catalogue.ranges(
                    item.version for item in self.build.compatibility_evidence if item.origin == "incompatible"
                ),
            )
        )
        lines = [
            tr(t"build-versions-works = Works in: {works}")
            if works
            else tr(t"build-versions-none = No release is confirmed yet.")
        ]
        if fails:
            lines.append(tr(t"build-versions-fails = Does not work in: {fails}"))
        nodes: list[_Node] = [
            sl.heading(tr(t"build-versions-heading = Versions of {title}")),
            sl.paragraph(Text.join("\n", lines)),
        ]
        if self.notice is not None:
            nodes.append(sl.status(self.notice))
        if self.deciding is not None:
            selected = next((result for result in self.pending if result.version == self.deciding), None)
            if selected is not None:
                nodes.append(sl.paragraph(_tally(selected)))
            nodes.append(self._decision(self.deciding))
            return tuple(nodes)
        if self.pending:
            tallies = sl.bullets(
                *(sl.bullet(_tally(result), key=result.version) for result in self.pending),
                key="pending",
            )
            nodes.append(
                sl.section(
                    sl.choices(
                        *(sl.choice(result.version, key=result.version) for result in self.pending),
                        on_change=self._choose,
                        key="decide",
                        placeholder=tr(t"build-versions-choose = Confirm or reject results for a release"),
                    ).windowed(tallies)
                    if self.may_decide
                    else tallies,
                    title=sl.heading(tr(t"build-versions-waiting = Waiting for confirmation")),
                )
            )
        result = sl.forms.FormSpec(
            tr(t"build-versions-add-title = Add a result"),
            (
                sl.forms.TextField(
                    key="version",
                    label=tr(t"build-versions-release = Minecraft release"),
                    description=tr(t"build-versions-release-help = For example 1.21.4, or Bedrock 1.21.50."),
                    maximum=80,
                ),
                sl.forms.ChoiceField[bool](
                    key="works",
                    label=tr(t"build-versions-result = Does the build work there?"),
                    options=(
                        sl.forms.ChoiceOption("works", tr(t"build-compatibility-works = Works"), value=True),
                        sl.forms.ChoiceOption("fails", tr(t"build-compatibility-fails = Does not work"), value=False),
                    ),
                ),
            ),
        )
        nodes.append(
            sl.actions(
                sl.form_trigger(
                    tr(t"build-versions-add = Add a result"),
                    result,
                    key="add",
                    on_submit=self._add,
                    emphasis=sl.semantic.Emphasis.STRONG,
                ),
                key="version-actions",
                overflow="wrap",
            )
        )
        return tuple(nodes)

    def _decision(self, version: str) -> _Node:
        def decide(*, compatible: bool | None) -> sl.semantic.Action:
            async def pressed(_event: sd.PressEvent[RedstoneSquid]) -> None:
                await self._settle(version, compatible)

            match compatible:
                case True:
                    label, key, tone = tr(t"build-versions-confirm-works = It works"), "works", sl.Tone.SUCCESS
                case False:
                    label, key, tone = tr(t"build-versions-confirm-fails = It does not work"), "fails", sl.Tone.DANGER
                case None:
                    label, key, tone = tr(t"build-versions-reject = Reject all"), "reject", sl.Tone.NEUTRAL
            return sl.action(label, sd.on_press(pressed), key=key, tone=tone)

        return sl.stack(
            sl.paragraph(
                tr(
                    t"build-versions-decide = What is true for {version}? Results that agree are confirmed "
                    t"and the rest are rejected."
                )
            ),
            sl.actions(
                decide(compatible=True),
                decide(compatible=False),
                decide(compatible=None),
                sl.action(tr(t"build-versions-cancel = Cancel"), self._cancel, key="cancel"),
                key="decision",
                overflow="wrap",
            ),
        )

    async def _choose(self, event: sl.ChoiceEvent) -> None:
        self.deciding = event.selected[0]
        self.notice = None

    async def _cancel(self, _event: sl.PressEvent) -> None:
        self.deciding = None

    async def _add(self, event: sl.SubmitEvent[Any]) -> None:
        assert self.build.id is not None
        counted = await (await self.acting()).build_compatibility.report(
            self.build.id, str(event.values["version"]), compatible=event.values["works"] is True
        )
        self.notice = (
            tr(t"build-versions-added = Saved.")
            if counted
            else tr(
                t"build-versions-added-pending = Thanks! Your result shows once a maintainer or moderator confirms it."
            )
        )
        await self._reload()

    async def _settle(self, version: str, compatible: bool | None) -> None:
        assert self.build.id is not None
        await (await self.acting()).build_compatibility.settle_reports(self.build.id, version, compatible=compatible)
        self.deciding = None
        self.notice = tr(t"build-versions-settled = Updated {version}.")
        await self._reload()

    async def _reload(self) -> None:
        assert self.build.id is not None
        application = await self.acting()
        self.build = await _approved(application.build_queries, self.build.id)
        self.pending = await application.build_compatibility.list_pending(self.build.id)


def _tally(result: PendingVersionResults) -> Text:
    version, works, fails = result.version, result.works, result.fails
    if not works:
        return tr(t"""
            build-versions-tally-fails = {{ $fails ->
                [one] {version}: {fails} member says it does not work
               *[other] {version}: {fails} members say it does not work
            }}
        """)
    if not fails:
        return tr(t"""
            build-versions-tally-works = {{ $works ->
                [one] {version}: {works} member says it works
               *[other] {version}: {works} members say it works
            }}
        """)
    return tr(t"build-versions-tally-split = {version}: works ({works}), does not work ({fails})")
