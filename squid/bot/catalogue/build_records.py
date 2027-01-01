"""Build comparisons and the holders of a title over time."""

from collections.abc import Mapping, Sequence
from functools import partial
from itertools import batched
from typing import Any, Self, override

import squid_ui as ui
import squid_ui.ext.discord as sd
import squid_ui_widgets as widgets
from squid.bot.catalogue.build_label import build_label, build_reference, build_subtitle
from squid.bot.catalogue.discovery import open_build
from squid.bot.frame import ScreenFrame
from squid.bot.navigation.screen_input import COMPARE
from squid.bot.routes import AppContent, AppNode, AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import CHROME, tr, truncate_display_text
from squid.bot.utils.autocomplete import BotInteraction, suggest
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import BuildNotFoundError
from squid.core.records.application.frontier_impact import FrontierImpact, FrontierRole
from squid.core.records.application.metrics import MetricUnit, RecordHolderSummary, RecordMetric
from squid.core.records.application.preview import MetricDelta, PreviewHolder, PreviewRecord, RecordPreview
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.application.results import RecordHolderPeriod
from squid.core.records.domain import RecordCriterion, RecordFact, RecordRelease, RecordVersionShortcut
from squid.core.records.domain.frontier import FrontierPoint
from squid.core.vocabulary import RECORD_FACTS, SEARCH_FIELDS, VERSION_SCOPES
from squid_i18n import Text
from squid_ui.content.text import md
from squid_ui.ext.discord import ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
HOLDER_LIMIT = 6


def _metric_label(key: str) -> Text:
    # Speed is not a search field.
    return RECORD_FACTS[RecordFact.SPEED] if key == "speed" else SEARCH_FIELDS[key]


def measurements_text(metrics: Mapping[str, RecordMetric]) -> Text:
    """Name a record's measurements on one line, such as "Volume 48 blocks · Opening time 4 gt"."""
    return Text.join(" · ", (Text(t"{_metric_label(key)} {metric.display}") for key, metric in metrics.items()))


def history_action(record_id: int, release: RecordRelease | None) -> ui.semantic.Action:
    return ui.action(
        tr(t"record-history-action = Record history"),
        HistoryScreen.open.bind(record_id=record_id, release_id=release.version_id if release else None),
    )


class HistoryScreen(Screen[None, Any, Any]):
    """Every holder period of a record, newest first."""

    record: PublicRecordDetail

    policy = ResponseSpec(audience="personal", timeout=600)

    @override
    def setup(self) -> None:
        # The reconstructed timeline can be incomplete when a completion date is missing.
        periods = list(reversed(self.record.history))
        include_current = bool(self.record.holder_builds) and (
            not periods
            or periods[0].held_until is not None
            or set(periods[0].build_ids) != set(self.record.holder_build_ids)
        )
        self.periods = (None, *periods) if include_current else tuple(periods)

    @router.route("/records/{record_id}/history")
    @classmethod
    async def open(cls, request: AppRequest, record_id: int, release_id: int | None = None) -> Self:
        version = str(release_id) if release_id else RecordVersionShortcut.ALL_TIME
        record = await request.client.current_application().public_records.get(record_id, version=version)
        if record is None:
            raise ScreenUnavailable(tr(t"record-history-unavailable = This record is unavailable."))
        return cls(record)

    @override
    def render(self) -> AppContent:
        record = self.record
        scope = (
            record.release.name(record.edition)
            if record.release
            else Text.join(" · ", (record.edition, VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]))
        )
        units = [unit for period in self.periods for unit in self._period(period)]
        return (
            ui.heading(record.catalogue_name.inline),
            ui.note(scope),
            record.refresh_pending and ui.note(tr(t"record-browse-pending = Newer inputs are waiting to be checked.")),
            not units and ui.note(tr(t"record-history-empty = No holder history is available.")),
            len(units) == 1 and units[0],
            len(units) > 1 and ui.paginated(*units, title=""),
        )

    def _period(self, period: RecordHolderPeriod | None) -> list[AppNode]:
        """A period's dates and measurements, then its holders in groups that keep their buttons."""
        record = self.record
        if period is None:
            holders = tuple(RecordHolderSummary.from_build(h) for h in record.holder_builds)
            dates = tr(t"record-history-current = Current holders")
            metrics = record.metrics
        else:
            holders = period.holders
            start = str(period.held_from.date())
            dates = (
                Text(f"{start} - {period.held_until.date()}")
                if period.held_until
                else tr(t"record-history-since = Since {start}")
            )
            metrics = period.metrics
        head: AppContent = (
            ui.heading(dates, level=3),
            bool(metrics) and record.criterion != RecordCriterion.FRONTIER and ui.paragraph(measurements_text(metrics)),
            not holders and ui.note(tr(t"record-history-hidden = No public build is available for this period.")),
        )
        if not holders:
            return [ui.stack(*head).unbreakable()]
        # The dates stay with the first holders; a long list continues on the next page.
        return [
            ui.stack(*(head if offset == 0 else ()), *self._holder_group(group)).unbreakable()
            for offset, group in enumerate(batched(holders, HOLDER_LIMIT, strict=False))
        ]

    def _holder_group(self, holders: Sequence[RecordHolderSummary]) -> AppContent:
        lines = []
        for holder in holders:
            creators = ", ".join(creator.name for creator in holder.creators)
            name = f"#{holder.build_id} {build_reference(holder).resolve()}" + (f" · {creators}" if creators else "")
            lines.append(truncate_display_text(name, 240))
        return (
            ui.paragraph("\n".join(lines)),
            ui.actions(
                *(
                    ui.action(
                        tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                        partial(open_build, build_id),
                    )
                    for build_id in (holder.build_id for holder in holders)
                ),
                overflow="wrap",
            ),
        )


class _CompareForm(ui.forms.Form[AppRequest]):
    title = tr(t"record-result-compare-other = Compare by ID")
    id = ui.forms.IntField(label=tr(t"bot-submission-build-browse-build-id = Build ID"), minimum=1, maximum=2147483647)


_OUTCOMES = {
    "holds": tr(t"record-result-holds = Holds"),
    "shares": tr(t"record-result-shares = Shares"),
    "ties_later": tr(t"record-result-later = Tied, completed later"),
    "loses": tr(t"record-result-behind = Behind"),
    "undecided": tr(t"record-result-undecided = Undecided"),
}

_FRONTIER_ROLES: Mapping[FrontierRole, Text] = {
    "displaced": tr(t"record-frontier-displaced = Knocks off"),
    "matched": tr(t"record-frontier-matched = Same point"),
    "smaller": tr(t"record-frontier-smaller = Next smaller"),
    "faster": tr(t"record-frontier-faster = Next faster"),
    "beaten_by": tr(t"record-frontier-beaten-by = Beaten by"),
}


def _scope(record: PreviewRecord) -> ui.TextLike:
    """The release a record is for, or its edition's all-time record."""
    if record.release:
        return record.release.name(record.edition)
    return Text.join(" · ", (record.edition, VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]))


def _measurements(record: PreviewRecord, deltas: tuple[MetricDelta, ...], *, same: bool) -> Text:
    lines: list[Text] = []
    for delta in deltas:
        label = _metric_label(delta.metric)
        if delta.metric == "completion_at":
            if record.criterion != RecordCriterion.FIRST and record.outcome != "ties_later":
                continue
            left = RecordMetric.render(delta.candidate, MetricUnit.DATE).display
            right = RecordMetric.render(delta.holder, MetricUnit.DATE).display
            value = left if same else f"{left} / {right}"
        else:
            if record.criterion == RecordCriterion.FIRST:
                continue
            if record.criterion == RecordCriterion.SMALLEST and delta.metric != "volume":
                continue
            if record.criterion == RecordCriterion.FASTEST and delta.metric == "volume":
                continue
            unit = MetricUnit(delta.unit)
            left = RecordMetric.render(delta.candidate, unit).display
            right = RecordMetric.render(delta.holder, unit).display
            value = left if same else f"{left} / {right}"
            if delta.difference:
                difference = RecordMetric.render(
                    abs(delta.difference if unit is MetricUnit.BLOCKS_PER_SECOND else int(delta.difference)), unit
                ).display
                sign = "+" if delta.difference > 0 else "-"
                value += f" ({sign}{difference})"
        lines.append(Text(t"{label} {value}"))
    return Text.join("\n", lines)


class BuildRecords(ui.Component[ComponentsV2Target, AppRequest]):
    """Show one category at a time for an approved build or a submission preview.

    Comparing with another build opens a comparison. Under a provided
    `widgets.navigation.current` it records a Back step for the screen to place;
    otherwise the comparison draws its own Back.
    """

    preview: RecordPreview
    build_id: int | None = None

    index: int = ui.state(0)
    comparison: tuple[PublicBuildSummary, PublicBuildSummary] | None = ui.state(None, opaque=True)

    @override
    def setup(self) -> None:
        self.records = self.preview.records + self.preview.left
        self._navigation: widgets.Navigation | None = None
        self._scope: widgets.navigation.Scope = ()

    def _outcome(self, index: int) -> Text:
        record = self.records[index]
        outcome = _OUTCOMES[record.outcome]
        if index >= len(self.preview.records):
            return Text.join(" → ", (outcome, tr(t"record-result-left = Leaves category")))
        if self.preview.compared and record.previous_outcome != record.outcome:
            before = (
                _OUTCOMES[record.previous_outcome] if record.previous_outcome else tr(t"record-result-enters = Enters")
            )
            return Text.join(" → ", (before, outcome))
        return outcome

    def summary(self, limit: int) -> AppContent:
        """Each record's name, scope and result, one per line, for a glance before the details."""
        lines: list[ui.TextLike] = [
            Text.join(" · ", (md(t"**{record.catalogue_name.inline}**"), self._outcome(index), _scope(record)))
            for index, record in enumerate(self.records[:limit])
        ]
        if (more := len(self.records) - limit) > 0:
            lines.append(CHROME.and_n_more(more))
        return (*self._notices(), bool(lines) and ui.paragraph(Text.join("\n", lines)).truncate())

    def _notices(self) -> AppContent:
        """What the preview could not check, or that it changes no record."""
        missing = bool(self.preview.missing_fields)
        return (
            missing and ui.note(self._missing_fields()),
            not missing and not self.records and ui.note(self._empty()),
        )

    def _missing_fields(self) -> Text:
        fields = ", ".join(
            SEARCH_FIELDS.get(key, Text(key.replace("_", " "))).resolve() for key in self.preview.missing_fields
        )
        return tr(t"record-result-missing = Missing {fields}")

    def _empty(self) -> Text:
        if self.build_id is not None:
            return tr(t"record-result-none = No matching record category.")
        if self.preview.compared:
            return tr(t"record-impact-unchanged = This edit doesn't change any record.")
        return tr(t"record-impact-none = It wouldn't take any record.")

    async def _select(self, event: ui.ChoiceEvent[AppRequest, int]) -> None:
        self.index = event.selected[0]

    async def compare(self, other_id: int, event: ui.ActionEvent[AppRequest]) -> None:
        """Open a comparison with another build."""
        assert self.build_id is not None
        if self.build_id == other_id:
            await event.notice(tr(t"record-result-choose-another = Choose a different build."))
            return
        try:
            self.comparison = await event.context.client.current_application().build_queries.compare(
                self.build_id, other_id
            )
        except BuildNotFoundError:
            await event.notice(tr(t"navigation-build-unavailable = That build is unavailable."))
            return
        if self._navigation is not None:
            self._navigation.enter(
                self, scope=self._scope, is_open=lambda: self.comparison is not None, close=self._close_comparison
            )

    async def _choose_holder(self, event: ui.ChoiceEvent[AppRequest]) -> None:
        action, identifier = event.selected[0].split("-")
        if action == "compare":
            await self.compare(int(identifier), event)
        else:
            await open_build(int(identifier), event)

    async def _submit(self, event: ui.SubmitEvent[AppRequest]) -> None:
        await self.compare(_CompareForm.from_submission(event).id, event)

    def _close_comparison(self) -> None:
        self.comparison = None

    async def _back(self, _event: ui.PressEvent[AppRequest]) -> None:
        self._close_comparison()

    def _frontier(self, record: PreviewRecord, frontier: FrontierImpact) -> AppContent:
        """The build's points, then the points around them, each with its holders."""
        points = (*frontier.points, *frontier.previous, *(rival.point for rival in frontier.rivals))
        unit = TimeUnit.for_timings([ticks for point in points for ticks in point.timings if ticks is not None])

        def performance(point: FrontierPoint) -> Text:
            parts = [
                tr(t"record-frontier-unknown-volume = Unknown volume")
                if point.volume is None
                else Text(RecordMetric.render(point.volume, MetricUnit.BLOCKS).display)
            ]
            for index, (method, ticks) in enumerate(zip(frontier.timings, point.timings, strict=True)):
                fact = RECORD_FACTS[method]
                if ticks is None:
                    parts.append(tr(t"record-frontier-unknown-timing = {fact} unknown"))
                elif method is RecordFact.SPEED:
                    parts.append(Text(RecordMetric.from_pace(ticks).display))
                else:
                    parts.append(unit.text(ticks) if index == 0 else Text(t"{fact} {unit.text(ticks)}"))
            return Text.join(" · ", parts)

        own = Text.join(", ", [performance(point) for point in frontier.points])
        if frontier.previous:
            own = Text.join(" → ", (Text.join(", ", [performance(point) for point in frontier.previous]), own))
        elif frontier.is_new:
            own = tr(t"record-frontier-new = New point: {own}")
        lines: list[ui.TextLike] = [md(t"**{own}**")]
        if frontier.is_new and not frontier.previous and all(rival.role != "displaced" for rival in frontier.rivals):
            lines.append(tr(t"record-frontier-fills-gap = Fills a gap. No build leaves the frontier."))
        if "smallest" in frontier.ends:
            lines.append(tr(t"record-frontier-smallest = Smallest on the frontier"))
        if "fastest" in frontier.ends:
            lines.append(tr(t"record-frontier-fastest = Fastest on the frontier"))

        holders = {holder.build_id: holder for holder in record.current_holders}
        listed: set[int] = set()
        rows: list[widgets.CollectionRow] = []
        warnings: list[AppNode] = []
        for index, rival in enumerate(frontier.rivals):
            texts: list[ui.TextLike] = [
                Text.join(" · ", (md(t"**{_FRONTIER_ROLES[rival.role]}**"), performance(rival.point)))
            ]
            choices: list[ui.semantic.Choice] = []
            for build_id in rival.point.holder_ids:
                holder = holders[build_id]
                texts.append(Text(self._holder_name(holder)))
                if build_id not in listed:
                    listed.add(build_id)
                    choices.extend(self._holder_choices(holder))
            rows.append(widgets.CollectionRow(ui.bullet(Text.join("\n", texts), key=index), tuple(choices)))
            if rival.unmeasured is not None:
                # Only the smallest point can lack a time, and only the fastest a volume.
                limit = (
                    RecordMetric.render(frontier.points[-1].volume or 0, MetricUnit.BLOCKS).display
                    if rival.unmeasured is RecordFact.FIXED_VOLUME
                    else unit.text(frontier.points[0].timings[0] or 0)
                )
                fact = RECORD_FACTS[rival.unmeasured]
                name = ", ".join(f"#{build_id}" for build_id in rival.point.holder_ids)
                warnings.append(
                    ui.note(
                        tr(
                            t"record-frontier-unmeasured = {name}: {fact} unknown. If it is {limit} or less, this build may not belong on the frontier."
                        )
                    )
                )
        return (
            ui.paragraph(Text.join("\n", lines)),
            bool(rows) and self._holder_list(rows),
            *warnings,
        )

    @staticmethod
    def _holder_name(holder: PreviewHolder) -> str:
        label = holder.given_name or (holder.catalogue_name.reference if holder.catalogue_name else "")
        return truncate_display_text(f"#{holder.build_id} {label}", 200)

    def _holder_choices(self, holder: PreviewHolder) -> tuple[ui.semantic.Choice, ...]:
        """Compare the build with a holder, or open the holder; nothing for the build itself."""
        build_id = holder.build_id
        if build_id == self.build_id:
            return ()
        label = holder.given_name or (holder.catalogue_name.reference if holder.catalogue_name else "")
        compare = ui.choice(
            tr(t"record-result-compare-holder = Compare with #{build_id!s}"),
            key=f"compare-{build_id}",
            description=label or None,
        )
        open_holder = ui.choice(
            tr(t"record-browse-open-holder = Open build #{build_id!s}"),
            key=f"open-{build_id}",
            description=label or None,
        )
        return (open_holder,) if self.build_id is None else (compare, open_holder)

    def _holder_list(self, rows: Sequence[widgets.CollectionRow]) -> AppNode:
        return widgets.collection_view(
            *rows,
            key="holder-actions",
            page_size=HOLDER_LIMIT,
            on_change=self._choose_holder,
            placeholder=tr(t"record-result-holder-choice = Choose a holder"),
        )

    def _holders(self, record: PreviewRecord) -> AppContent:
        holders = record.current_holders
        if not holders:
            return ()
        candidate = f"#{self.build_id}" if self.build_id else tr(t"record-result-proposed = Proposed")
        deltas = holders[0].deltas if len(holders) > 1 else ()
        shared = bool(deltas) and all(holder.deltas == deltas for holder in holders)
        proposed = not any(holder.build_id == self.build_id for holder in holders)
        head: AppContent = (
            shared and proposed and ui.note(tr(t"record-result-coholders = {candidate} / Current holders")),
            shared and ui.paragraph(_measurements(record, deltas, same=not proposed)),
        )
        rows = []
        for holder in holders:
            build_id = holder.build_id
            same = build_id == self.build_id
            name = self._holder_name(holder)
            lines: list[ui.TextLike] = [tr(t"record-result-holder = Holder {name}")]
            if holder.deltas and not shared:
                if not same:
                    lines.append(Text(t"{candidate} / #{build_id!s}"))
                lines.append(_measurements(record, holder.deltas, same=same))
            summary = Text.join("\n", lines)
            if len(holders) == 1:
                if same:
                    return (ui.paragraph(summary),)
                return ui.paragraph(summary), ui.action_row(
                    ui.action(
                        tr(t"record-result-compare = Compare builds"),
                        partial(self.compare, build_id),
                    )
                    if self.build_id
                    else None,
                    ui.action(
                        tr(t"record-browse-open-holder = Open build #{build_id!s}"), partial(open_build, build_id)
                    ),
                )
            rows.append(widgets.CollectionRow(ui.bullet(summary, key=build_id), self._holder_choices(holder)))
        return *head, self._holder_list(rows)

    @override
    def render(self) -> AppContent:
        self._navigation = ui.use(widgets.navigation.current, default=None)
        self._scope = ui.use(widgets.navigation.scope, default=())
        compare = (
            ui.form_trigger(_CompareForm.title, _CompareForm().spec(), on_submit=self._submit)
            if self.build_id is not None
            else None
        )
        if self.comparison:
            left, right = self.comparison
            build_id = right.id
            return (
                _BuildComparison(left, right),
                ui.action_row(
                    ui.action(
                        tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                        partial(open_build, build_id),
                    ),
                    compare,
                    None
                    if self._navigation is not None
                    else ui.action(tr(t"record-result-back = Back"), self._back, key="back", mode=ui.NAVIGATION_MODE),
                ),
            )
        record = self.records[self.index] if self.records else None
        history = history_action(record.record_id, record.release) if record and record.record_id else None
        return (
            *self._notices(),
            *(self._category(record) if record is not None else ()),
            len(self.records) > 1
            and ui.choices(
                *(
                    ui.choice(
                        row.catalogue_name.inline,
                        key=i,
                        description=Text.join(
                            " · ", (row.release.name(row.edition) if row.release else row.edition, self._outcome(i))
                        ),
                    )
                    for i, row in enumerate(self.records)
                ),
                selection=(self.index,),
                on_change=self._select,
            ).windowed(initial=self.index),
            any((history, compare)) and ui.action_row(history, compare),
        )

    def _category(self, record: PreviewRecord) -> AppContent:
        """The selected category's result and its current holders."""
        fields = ", ".join(RECORD_FACTS[fact].resolve() for fact in record.missing)
        return (
            ui.heading(record.catalogue_name.inline),
            ui.paragraph(Text.join(" · ", (self._outcome(self.index), _scope(record)))),
            bool(record.missing)
            and self.build_id is not None
            and ui.note(tr(t"record-result-missing = Missing {fields}")).truncate(),
            *(self._frontier(record, record.frontier) if record.frontier is not None else self._holders(record)),
        )


class BuildRecordsScreen(Screen[None, Any, Any]):
    preview: RecordPreview
    build_id: int

    policy = ResponseSpec(audience="personal", timeout=600)

    @override
    def setup(self) -> None:
        self.content = BuildRecords(self.preview, self.build_id)
        self.navigation = widgets.Navigation()

    def command_input(self, command: sd.ScreenCommand) -> sd.CommandInput[int] | None:
        """/compare takes a build to compare this one with."""
        if command is not COMPARE:
            return None
        build_id = self.content.build_id
        return sd.CommandInput(
            tr(t"record-result-compare-target = Build #{build_id} records"), self._suggest, self._compare
        )

    async def _suggest(self, interaction: BotInteraction, query: str) -> list[tuple[str, int]]:
        source = interaction.client.current_application().suggestions.registry.resolve("builds")
        matches = (await suggest(interaction, source, query, {})).items
        return [(match.label, int(match.value)) for match in matches if int(match.value) != self.content.build_id]

    async def _compare(self, event: ui.ActionEvent[AppRequest], other_id: int) -> None:
        before = self.content.comparison
        await self.content.compare(other_id, event)
        if self.content.comparison is not before:
            await event.notice(tr(t"record-result-comparing = Comparing with #{other_id}."))

    @router.route("/builds/{build_id}/records")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        try:
            return cls(await request.client.current_application().record_previews.build(build_id, None), build_id)
        except BuildNotFoundError as exc:
            raise ScreenUnavailable(tr(t"navigation-build-unavailable = That build is unavailable.")) from exc

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        preview = self.content.preview
        name = preview.catalogue_name.reference if preview.catalogue_name else ""
        return ScreenFrame(
            title=None if self.content.comparison else f"#{self.content.build_id} {name}", body=self.content
        )


class _BuildComparison(ui.StatelessComponent[ComponentsV2Target, AppRequest]):
    left: PublicBuildSummary
    right: PublicBuildSummary

    @override
    def render(self) -> AppContent:
        lines = self._measurements()
        return (
            *(node for build in (self.left, self.right) for node in self._title(build)),
            bool(lines) and ui.paragraph(Text.join("\n", [Text(f"#{self.left.id} / #{self.right.id}"), *lines])),
            *(self._versions_and_tags(build) for build in (self.left, self.right)),
        )

    @staticmethod
    def _title(build: PublicBuildSummary) -> AppContent:
        subtitle = build_subtitle(build)
        return (
            ui.heading(Text(t"#{build.id!s} {build_label(build, formal=True)}")),
            subtitle is not None and ui.note(truncate_display_text(subtitle.resolve(), 240)),
            bool(build.creators)
            and ui.note(truncate_display_text(", ".join(creator.name for creator in build.creators), 180)),
        )

    @staticmethod
    def _versions_and_tags(build: PublicBuildSummary) -> ui.Conditional[AppNode]:
        releases = ", ".join(map(str, build.version_ranges)) or str(build.version_spec)
        tags = ", ".join(tag.name for tag in build.tags)
        details = " · ".join(item for item in (releases, tags) if item)
        return details and ui.note(truncate_display_text(f"#{build.id} {details}", 500))

    def _measurements(self) -> list[Text]:
        # Normalize both builds before choosing one time unit for the comparison.
        left, right = (
            TimingConvention.newest_door_timings((build.opening_time, build.closing_time), build.timing_convention)
            for build in (self.left, self.right)
        )
        unit = TimeUnit.for_timings((*left, *right))
        labels = (
            tr(t"record-result-size = Size"),
            SEARCH_FIELDS["volume"],
            SEARCH_FIELDS["opening_time"],
            SEARCH_FIELDS["closing_time"],
        )
        first = self._values(self.left, unit, *left)
        second = self._values(self.right, unit, *right)
        return [
            Text(t"{label}  {a} / {b}")
            for label, a, b in zip(labels, first, second, strict=True)
            if a != "—" or b != "—"
        ]

    @staticmethod
    def _values(build: PublicBuildSummary, unit: TimeUnit, opening: int | None, closing: int | None) -> tuple[str, ...]:
        def measured(value: str | None, approximate: bool) -> str:
            if value is None:
                return "—"
            return ("≈" if approximate else "") + value

        size = build.dimensions
        values = (size.width, size.height, size.depth)
        dimensions = " x ".join(str(value) if value is not None else "?" for value in values)
        return (
            measured(None if dimensions == "? x ? x ?" else dimensions, build.dimensions_approximate),
            measured(
                RecordMetric.render(build.volume, MetricUnit.BLOCKS).display if build.volume is not None else None,
                build.volume_approximate,
            ),
            measured(unit.text(opening).resolve() if opening is not None else None, build.opening_time_approximate),
            measured(unit.text(closing).resolve() if closing is not None else None, build.closing_time_approximate),
        )
