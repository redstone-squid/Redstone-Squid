"""Build comparisons and the holders of a title over time."""

from dataclasses import dataclass
from functools import partial
from itertools import batched
from typing import Any, Self, override

import squid_ui as ui
import squid_ui.ext.discord as sd
import squid_ui_widgets as widgets
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.discovery import open_build
from squid.bot.frame import ScreenFrame
from squid.bot.navigation.screen_input import COMPARE
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import CHROME, tr, truncate_display_text
from squid.bot.utils.autocomplete import BotInteraction, suggest
from squid.core.builds.application.durations import TimeUnit
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.errors import BuildNotFoundError
from squid.core.records.application.metrics import MetricUnit, RecordHolderSummary, RecordMetric
from squid.core.records.application.preview import MetricDelta, PreviewRecord, RecordPreview
from squid.core.records.application.read_models import PublicRecordDetail
from squid.core.records.domain import RecordCriterion, RecordRelease, RecordVersionShortcut
from squid.core.vocabulary import RECORD_FACTS, SEARCH_FIELDS, VERSION_SCOPES
from squid_i18n import Text
from squid_ui.content.text import md
from squid_ui.ext.discord import ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
type Node = ui.LayoutNode[ComponentsV2Target, AppRequest]
HOLDER_LIMIT = 6


def history_action(record_id: int, release: RecordRelease | None) -> ui.semantic.RoutedAction:
    return ui.routed_action(
        tr(t"record-history-action = Record history"),
        HistoryScreen.open.custom_id(record_id=record_id, release_id=release.version_id if release else None),
        key="record-history",
    )


class HistoryScreen(Screen[None, Any, Any]):
    """Move through holder periods without losing the originating search or build."""

    policy = ResponseSpec(audience="personal", timeout=600)
    index: int = ui.state(0)

    def __init__(self, record: PublicRecordDetail) -> None:
        self.record = record
        # The reconstructed timeline can be incomplete when a completion date is missing.
        periods = list(reversed(record.history))
        include_current = bool(record.holder_builds) and (
            not periods
            or periods[0].held_until is not None
            or set(periods[0].build_ids) != set(record.holder_build_ids)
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

    async def _move(self, step: int, _event: ui.PressEvent) -> None:
        self.index += step

    @override
    def render(self) -> tuple[Node, ...]:
        record = self.record
        scope = (
            record.release.name(record.edition)
            if record.release
            else Text.join(" · ", (record.edition, VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]))
        )
        nodes: list[Node] = [ui.heading(record.catalogue_name.inline), ui.note(scope)]
        if record.refresh_pending:
            nodes.append(ui.note(tr(t"record-browse-pending = Newer inputs are waiting to be checked.")))
        if not self.periods:
            return (*nodes, ui.note(tr(t"record-history-empty = No holder history is available.")))
        period = self.periods[self.index]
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
        nodes.append(ui.heading(dates))
        if metrics and record.criterion != RecordCriterion.FRONTIER:
            nodes.append(
                ui.paragraph(
                    Text.join(
                        " · ", [Text(t"{SEARCH_FIELDS[key]} {metric.display}") for key, metric in metrics.items()]
                    )
                )
            )
        if not holders:
            nodes.append(ui.note(tr(t"record-history-hidden = No public build is available for this period.")))
        pages: list[Node] = []
        for start_index in range(0, len(holders), HOLDER_LIMIT):
            group = holders[start_index : start_index + HOLDER_LIMIT]
            lines = []
            for holder in group:
                label = build_label(holder).resolve()
                creators = ", ".join(creator.name for creator in holder.creators)
                name = f"#{holder.build_id} {label}" + (f" · {creators}" if creators else "")
                lines.append(truncate_display_text(name, 240))
            pages.append(
                ui.stack(
                    ui.paragraph("\n".join(lines)),
                    ui.actions(
                        *(
                            ui.action(
                                tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                                partial(open_build, build_id),
                                key=f"history-holder-{build_id}",
                            )
                            for build_id in (holder.build_id for holder in group)
                        ),
                        key=f"open-holders-{start_index}",
                        overflow="wrap",
                    ),
                ).unbreakable()
            )
        if pages:
            nodes.append(pages[0] if len(pages) == 1 else ui.paginated(*pages, key="holders", title="", page_size=1))
        if len(self.periods) > 1:
            nodes.append(
                ui.action_row(
                    ui.action(
                        tr(t"record-history-newer = Newer"),
                        partial(self._move, -1),
                        key="newer",
                        available=self.index > 0,
                    ),
                    ui.action(
                        tr(t"record-history-older = Older"),
                        partial(self._move, 1),
                        key="older",
                        available=self.index + 1 < len(self.periods),
                    ),
                )
            )
        return tuple(nodes)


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


def _scope(record: PreviewRecord) -> ui.TextLike:
    """The release a record is for, or its edition's all-time record."""
    if record.release:
        return record.release.name(record.edition)
    return Text.join(" · ", (record.edition, VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]))


def _measurements(record: PreviewRecord, deltas: tuple[MetricDelta, ...], *, same: bool) -> Text:
    lines: list[Text] = []
    for delta in deltas:
        label = SEARCH_FIELDS[delta.metric]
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
                difference = RecordMetric.render(abs(int(delta.difference)), unit).display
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

    index: int = ui.state(0)
    comparison: tuple[PublicBuildSummary, PublicBuildSummary] | None = ui.state(None, opaque=True)

    def __init__(self, preview: RecordPreview, build_id: int | None = None) -> None:
        self.preview = preview
        self.records = preview.records + preview.left
        self.build_id = build_id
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

    def summary(self, limit: int) -> tuple[Node, ...]:
        """Each record's name, scope and result, one per line, for a glance before the details."""
        nodes: list[Node] = []
        if self.preview.missing_fields:
            nodes.append(ui.note(self._missing_fields()))
        if not self.records and not nodes:
            nodes.append(ui.note(self._empty()))
        lines: list[ui.TextLike] = [
            Text.join(" · ", (md(t"**{record.catalogue_name.inline}**"), self._outcome(index), _scope(record)))
            for index, record in enumerate(self.records[:limit])
        ]
        if (more := len(self.records) - limit) > 0:
            lines.append(CHROME.and_n_more(more))
        if lines:
            nodes.append(ui.paragraph(Text.join("\n", lines)).truncate())
        return tuple(nodes)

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

    async def _select(self, event: ui.ChoiceEvent[AppRequest]) -> None:
        self.index = int(event.selected[0])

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
            await event.context.client.ui_router.dispatch(event.context, f"/builds/{identifier}")

    async def _submit(self, event: ui.SubmitEvent[AppRequest]) -> None:
        await self.compare(_CompareForm.from_submission(event).id, event)

    def _close_comparison(self) -> None:
        self.comparison = None

    async def _back(self, _event: ui.PressEvent[AppRequest]) -> None:
        self._close_comparison()

    @override
    def render(self) -> tuple[Node, ...]:
        self._navigation = ui.use(widgets.navigation.current, default=None)
        self._scope = ui.use(widgets.navigation.scope, default=())
        compare = (
            ui.form_trigger(_CompareForm.title, _CompareForm().spec(), key="compare-id", on_submit=self._submit)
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
                        key="other",
                    ),
                    compare,
                    None
                    if self._navigation is not None
                    else ui.action(tr(t"record-result-back = Back"), self._back, key="back", mode=ui.NAVIGATION_MODE),
                ),
            )
        nodes: list[Node] = []
        if self.preview.missing_fields:
            nodes.append(ui.note(self._missing_fields()))
        if not self.records:
            if not nodes:
                nodes.append(ui.note(self._empty()))
            if compare:
                nodes.append(ui.action_row(compare))
            return tuple(nodes)
        record = self.records[self.index]
        nodes.append(ui.heading(record.catalogue_name.inline))
        nodes.append(ui.paragraph(Text.join(" · ", (self._outcome(self.index), _scope(record)))))
        if record.missing and self.build_id is not None:
            fields = ", ".join(RECORD_FACTS[fact].resolve() for fact in record.missing)
            nodes.append(ui.note(tr(t"record-result-missing = Missing {fields}")).truncate())
        pages: list[Node] = []
        for page, holders in enumerate(batched(record.current_holders, HOLDER_LIMIT, strict=False)):
            rows: list[Node] = []
            options = []
            deltas = holders[0].deltas if len(holders) > 1 else ()
            shared = bool(deltas) and all(holder.deltas == deltas for holder in holders)
            candidate = f"#{self.build_id}" if self.build_id else tr(t"record-result-proposed = Proposed")
            if shared:
                same = any(holder.build_id == self.build_id for holder in holders)
                if not same:
                    rows.append(ui.note(tr(t"record-result-coholders = {candidate} / Current holders")))
                rows.append(ui.paragraph(_measurements(record, deltas, same=same)))
            for holder in holders:
                build_id = holder.build_id
                same = build_id == self.build_id
                label = holder.given_name or (holder.catalogue_name.inline if holder.catalogue_name else "")
                name = truncate_display_text(f"#{build_id} {label}", 200)
                lines: list[ui.TextLike] = [tr(t"record-result-holder = Holder {name}")]
                if holder.deltas and not shared:
                    if not same:
                        lines.append(Text(t"{candidate} / #{build_id!s}"))
                    lines.append(_measurements(record, holder.deltas, same=same))
                rows.append(ui.paragraph(Text.join("\n", lines)))
                if same:
                    continue
                open_label = tr(t"record-browse-open-holder = Open build #{build_id!s}")
                if len(holders) == 1:
                    rows.append(
                        ui.action_row(
                            ui.action(
                                tr(t"record-result-compare = Compare builds"),
                                partial(self.compare, build_id),
                                key=f"compare-{build_id}",
                            )
                            if self.build_id
                            else None,
                            ui.action(open_label, partial(open_build, build_id), key=f"holder-{build_id}"),
                        )
                    )
                else:
                    description = truncate_display_text(label, 95) or None
                    if self.build_id:
                        options.append(
                            ui.choice(
                                tr(t"record-result-compare-holder = Compare with #{build_id!s}"),
                                key=f"compare-{build_id}",
                                description=description,
                            )
                        )
                    options.append(ui.choice(open_label, key=f"open-{build_id}", description=description))
            if options:
                rows.append(
                    ui.choices(
                        *options,
                        key=f"holder-actions-{page}",
                        on_change=self._choose_holder,
                        placeholder=tr(t"record-result-holder-choice = Choose a holder"),
                    )
                )
            pages.append(ui.stack(*rows).unbreakable())
        if pages:
            nodes.append(
                pages[0]
                if len(pages) == 1
                else ui.paginated(*pages, key=f"holders-{self.index}", title="", page_size=1)
            )
        if len(self.records) > 1:
            nodes.append(
                ui.choices(
                    *(
                        ui.choice(
                            truncate_display_text(row.catalogue_name.inline, 100),
                            key=str(i),
                            description=Text.join(
                                " · ", (row.release.name(row.edition) if row.release else row.edition, self._outcome(i))
                            ),
                        )
                        for i, row in enumerate(self.records)
                    ),
                    key="category",
                    selection=(str(self.index),),
                    on_change=self._select,
                ).windowed(initial=str(self.index))
            )
        history = history_action(record.record_id, record.release) if record.record_id else None
        if history or compare:
            nodes.append(ui.action_row(history, compare))
        return tuple(nodes)


class BuildRecordsScreen(Screen[None, Any, Any]):
    policy = ResponseSpec(audience="personal", timeout=600)

    def __init__(self, preview: RecordPreview, build_id: int) -> None:
        self.content = BuildRecords(preview, build_id)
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
        name = preview.catalogue_name.inline if preview.catalogue_name else ""
        return ScreenFrame(
            title=None if self.content.comparison else f"#{self.content.build_id} {name}", body=self.content
        )


@dataclass(frozen=True, slots=True)
class _BuildComparison(ui.StatelessComponent[ComponentsV2Target, AppRequest]):
    left: PublicBuildSummary
    right: PublicBuildSummary

    @override
    def render(self) -> list[Node]:
        nodes: list[Node] = []
        for build in (self.left, self.right):
            nodes.append(ui.heading(Text(t"#{build.id!s} {build_label(build, formal=True)}")))
            if subtitle := build_subtitle(build):
                nodes.append(ui.note(truncate_display_text(subtitle.resolve(), 240)))
            if build.creators:
                nodes.append(ui.note(truncate_display_text(", ".join(c.name for c in build.creators), 180)))

        if lines := self._measurements():
            nodes.append(ui.paragraph(Text.join("\n", [Text(f"#{self.left.id} / #{self.right.id}"), *lines])))

        for build in (self.left, self.right):
            releases = ", ".join(map(str, build.version_ranges)) or build.version_spec
            tags = ", ".join(tag.name for tag in build.tags)
            details = " · ".join(item for item in (releases, tags) if item)
            if details:
                nodes.append(ui.note(truncate_display_text(f"#{build.id} {details}", 500)))
        return nodes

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
