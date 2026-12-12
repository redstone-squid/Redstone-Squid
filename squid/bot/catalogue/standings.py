"""Build comparisons and the holders of a title over time."""

from dataclasses import replace
from functools import partial
from itertools import batched
from typing import Any, Self, override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_label, build_subtitle
from squid.bot.catalogue.discovery import open_build
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.ui import tr, truncate_display_text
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
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()
type Node = sl.LayoutNode[ComponentsV2Target, AppRequest]
HOLDER_LIMIT = 6


def history_action(record_id: int, release: RecordRelease | None) -> sl.semantic.RoutedAction:
    return sl.routed_action(
        tr(t"record-history-action = Record history"),
        HistoryScreen.open.custom_id(record_id=record_id, release_id=release.version_id if release else None),
        key="record-history",
    )


class HistoryScreen(sd.Screen[None, Any, Any]):
    """Move through holder periods without losing the originating search or build."""

    policy = sd.ResponseSpec(audience="personal", timeout=600)
    index: int = sl.state(0)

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

    async def _move(self, step: int, _event: sl.PressEvent) -> None:
        self.index += step

    @override
    def render(self) -> tuple[Node, ...]:
        record = self.record
        scope = (
            record.release.name(record.edition)
            if record.release
            else Text.join(" · ", (record.edition, VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]))
        )
        nodes: list[Node] = [sl.heading(record.catalogue_name.inline), sl.note(scope)]
        if record.refresh_pending:
            nodes.append(sl.note(tr(t"record-browse-pending = Newer inputs are waiting to be checked.")))
        if not self.periods:
            return (*nodes, sl.note(tr(t"record-history-empty = No holder history is available.")))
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
        nodes.append(sl.heading(dates))
        if metrics and record.criterion != RecordCriterion.FRONTIER:
            nodes.append(
                sl.paragraph(
                    Text.join(
                        " · ", [Text(t"{SEARCH_FIELDS[key]} {metric.display}") for key, metric in metrics.items()]
                    )
                )
            )
        if not holders:
            nodes.append(sl.note(tr(t"record-history-hidden = No public build is available for this period.")))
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
                sl.stack(
                    sl.paragraph("\n".join(lines)),
                    sl.actions(
                        *(
                            sl.action(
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
            nodes.append(pages[0] if len(pages) == 1 else sl.paginated(*pages, key="holders", title="", page_size=1))
        if len(self.periods) > 1:
            nodes.append(
                sl.action_row(
                    sl.action(
                        tr(t"record-history-newer = Newer"),
                        partial(self._move, -1),
                        key="newer",
                        available=self.index > 0,
                    ),
                    sl.action(
                        tr(t"record-history-older = Older"),
                        partial(self._move, 1),
                        key="older",
                        available=self.index + 1 < len(self.periods),
                    ),
                )
            )
        return tuple(nodes)


class _CompareForm(sl.forms.Form[AppRequest]):
    title = tr(t"standing-compare-other = Compare by ID")
    id = sl.forms.IntField(label=tr(t"bot-submission-build-browse-build-id = Build ID"), minimum=1, maximum=2147483647)


_OUTCOMES = {
    "holds": tr(t"standing-holds = Holds"),
    "shares": tr(t"standing-shares = Shares"),
    "ties_later": tr(t"standing-later = Tied, completed later"),
    "loses": tr(t"standing-behind = Behind"),
    "undecided": tr(t"standing-undecided = Undecided"),
}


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


class Standings(sl.Component[ComponentsV2Target, AppRequest]):
    """Show one category at a time for an approved build or a submission preview."""

    index: int = sl.state(0)
    comparison: tuple[PublicBuildSummary, PublicBuildSummary] | None = sl.state(None, opaque=True)

    def __init__(self, preview: RecordPreview, build_id: int | None = None) -> None:
        self.preview = preview
        self.records = preview.records + preview.left
        self.build_id = build_id

    def _outcome(self, index: int) -> Text:
        record = self.records[index]
        outcome = _OUTCOMES[record.outcome]
        if index >= len(self.preview.records):
            return Text.join(" → ", (outcome, tr(t"standing-left = Leaves category")))
        if self.preview.compared and record.previous_outcome != record.outcome:
            before = _OUTCOMES[record.previous_outcome] if record.previous_outcome else tr(t"standing-enters = Enters")
            return Text.join(" → ", (before, outcome))
        return outcome

    async def _select(self, event: sl.ChoiceEvent[AppRequest]) -> None:
        self.index = int(event.selected[0])

    async def _move(self, step: int, _event: sl.PressEvent) -> None:
        self.index += step

    async def _compare(self, other_id: int, event: sl.ActionEvent[AppRequest]) -> None:
        assert self.build_id is not None
        if self.build_id == other_id:
            await event.notice(tr(t"standing-choose-another = Choose a different build."))
            return
        try:
            self.comparison = await event.context.client.current_application().build_queries.compare(
                self.build_id, other_id
            )
        except BuildNotFoundError:
            await event.notice(tr(t"navigation-build-unavailable = That build is unavailable."))

    async def _choose_holder(self, event: sl.ChoiceEvent[AppRequest]) -> None:
        action, identifier = event.selected[0].split("-")
        if action == "compare":
            await self._compare(int(identifier), event)
        else:
            routes = event.context.client.ui_router
            await routes.dispatch(event.context, routes.resolve(f"/builds/{identifier}"))

    async def _submit(self, event: sl.SubmitEvent[AppRequest]) -> None:
        await self._compare(_CompareForm.from_submission(event).id, event)

    async def _back(self, _event: sl.PressEvent) -> None:
        self.comparison = None

    @override
    def render(self) -> tuple[Node, ...]:
        compare = (
            sl.form_trigger(_CompareForm.title, _CompareForm().spec(), key="compare-id", on_submit=self._submit)
            if self.build_id is not None
            else None
        )
        if self.comparison:
            left, right = self.comparison
            build_id = right.id
            return (
                *_comparison(left, right),
                sl.action_row(
                    sl.action(
                        tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                        partial(open_build, build_id),
                        key="other",
                    ),
                    compare,
                    sl.action(tr(t"standing-back = Back"), self._back, key="back"),
                ),
            )
        nodes: list[Node] = []
        if self.preview.missing_fields:
            fields = ", ".join(
                SEARCH_FIELDS.get(key, Text(key.replace("_", " "))).resolve() for key in self.preview.missing_fields
            )
            nodes.append(sl.note(tr(t"standing-missing = Missing {fields}")))
        if not self.records:
            if not nodes:
                nodes.append(sl.note(tr(t"standing-none = No matching record category.")))
            if compare:
                nodes.append(sl.action_row(compare))
            return tuple(nodes)
        record = self.records[self.index]
        scope = (
            record.release.name(record.edition)
            if record.release
            else Text.join(" · ", (record.edition, VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]))
        )
        nodes.append(sl.heading(record.catalogue_name.inline))
        nodes.append(sl.paragraph(Text.join(" · ", (self._outcome(self.index), scope))))
        if record.missing:
            missing = []
            for gap in record.missing:
                field = RECORD_FACTS[gap.fact].resolve()
                missing.append(f"#{gap.build_id} {field}" if gap.build_id else field)
            fields = ", ".join(missing)
            nodes.append(sl.note(tr(t"standing-missing = Missing {fields}")).truncate())
        pages: list[Node] = []
        for page, holders in enumerate(batched(record.current_holders, HOLDER_LIMIT, strict=False)):
            rows: list[Node] = []
            options = []
            shared = (
                len(holders) > 1
                and bool(holders[0].deltas)
                and all(holder.deltas == holders[0].deltas for holder in holders)
            )
            candidate = f"#{self.build_id}" if self.build_id else tr(t"standing-proposed = Proposed")
            if shared:
                same = any(holder.build_id == self.build_id for holder in holders)
                if not same:
                    rows.append(sl.note(tr(t"standing-coholders = {candidate} / Current holders")))
                rows.append(sl.paragraph(_measurements(record, holders[0].deltas, same=same)))
            for holder in holders:
                build_id = holder.build_id
                same = build_id == self.build_id
                label = holder.given_name or (holder.catalogue_name.inline if holder.catalogue_name else "")
                name = truncate_display_text(f"#{build_id} {label}", 200)
                lines: list[sl.TextLike] = [tr(t"standing-holder = Holder {name}")]
                if holder.deltas and not shared:
                    if not same:
                        lines.append(Text(t"{candidate} / #{build_id!s}"))
                    lines.append(_measurements(record, holder.deltas, same=same))
                rows.append(sl.paragraph(Text.join("\n", lines)))
                if same:
                    continue
                open_label = tr(t"record-browse-open-holder = Open build #{build_id!s}")
                if len(holders) == 1:
                    rows.append(
                        sl.action_row(
                            sl.action(
                                tr(t"standing-compare = Compare builds"),
                                partial(self._compare, build_id),
                                key=f"compare-{build_id}",
                            )
                            if self.build_id
                            else None,
                            sl.action(open_label, partial(open_build, build_id), key=f"holder-{build_id}"),
                        )
                    )
                else:
                    description = truncate_display_text(label, 95) or None
                    if self.build_id:
                        options.append(
                            sl.choice(
                                tr(t"standing-compare-holder = Compare with #{build_id!s}"),
                                key=f"compare-{build_id}",
                                description=description,
                            )
                        )
                    options.append(sl.choice(open_label, key=f"open-{build_id}", description=description))
            if options:
                rows.append(
                    sl.choices(
                        *options,
                        key=f"holder-actions-{page}",
                        on_change=self._choose_holder,
                        placeholder=tr(t"standing-holder-choice = Choose a holder"),
                    )
                )
            pages.append(sl.stack(*rows).unbreakable())
        if pages:
            nodes.append(
                pages[0]
                if len(pages) == 1
                else sl.paginated(*pages, key=f"holders-{self.index}", title="", page_size=1)
            )
        start = self.index // 25 * 25
        if len(self.records) > 1:
            nodes.append(
                sl.choices(
                    *(
                        sl.choice(
                            truncate_display_text(row.catalogue_name.inline, 100),
                            key=str(i),
                            description=Text.join(
                                " · ", (row.release.name(row.edition) if row.release else row.edition, self._outcome(i))
                            ),
                        )
                        for i, row in enumerate(self.records[start : start + 25], start)
                    ),
                    key="category",
                    selection=(str(self.index),),
                    on_change=self._select,
                )
            )
        history = history_action(record.record_id, record.release) if record.record_id else None
        if history or compare or len(self.records) > 25:
            nodes.append(
                sl.action_row(
                    sl.action(
                        tr(t"standing-previous = Previous"),
                        partial(self._move, start - 25 - self.index),
                        key="previous",
                        available=self.index >= 25,
                    )
                    if len(self.records) > 25
                    else None,
                    sl.action(
                        tr(t"standing-next = Next"),
                        partial(self._move, start + 25 - self.index),
                        key="next",
                        available=start + 25 < len(self.records),
                    )
                    if len(self.records) > 25
                    else None,
                    history,
                    compare,
                )
            )
        return tuple(nodes)


class StandingsScreen(sd.Screen[None, Any, Any]):
    policy = sd.ResponseSpec(audience="personal", timeout=600)

    def __init__(self, preview: RecordPreview, build_id: int) -> None:
        self.content = Standings(preview, build_id)

    @router.route("/builds/{build_id}/standings")
    @classmethod
    async def open(cls, request: AppRequest, build_id: int) -> Self:
        try:
            return cls(await request.client.current_application().record_previews.build(build_id, None), build_id)
        except BuildNotFoundError as exc:
            raise ScreenUnavailable(tr(t"navigation-build-unavailable = That build is unavailable.")) from exc

    @override
    def render(self) -> tuple[Node, ...]:
        if self.content.comparison:
            return (self.content,)
        preview = self.content.preview
        name = preview.catalogue_name.inline if preview.catalogue_name else ""
        return (sl.heading(f"#{self.content.build_id} {name}"), self.content)


def _comparison(left: PublicBuildSummary, right: PublicBuildSummary) -> tuple[Node, ...]:
    # Compare like with like when the submitters used different timing conventions.
    left, right = (
        replace(
            b,
            opening_time=TimingConvention.convert_ticks(b.opening_time, b.timing_convention),
            closing_time=TimingConvention.convert_ticks(b.closing_time, b.timing_convention),
            timing_convention=TimingConvention.NEWEST,
        )
        for b in (left, right)
    )
    unit = TimeUnit.for_timings((left.opening_time, right.opening_time, left.closing_time, right.closing_time))
    nodes: list[Node] = []
    rows: dict[str, list[str]] = {}
    for build in (left, right):
        nodes.append(sl.heading(Text(t"#{build.id!s} {build_label(build, formal=True)}")))
        if subtitle := build_subtitle(build):
            nodes.append(sl.note(truncate_display_text(subtitle.resolve(), 240)))
        if build.creators:
            nodes.append(sl.note(truncate_display_text(", ".join(c.name for c in build.creators), 180)))
        size = build.dimensions
        dimensions = " x ".join(
            str(value) if value is not None else "?" for value in (size.width, size.height, size.depth)
        )
        rows.setdefault(tr(t"standing-size = Size").resolve(), []).append(
            "—" if dimensions == "? x ? x ?" else ("≈" if build.dimensions_approximate else "") + dimensions
        )
        for key, value, approximate in (
            ("volume", build.volume, build.volume_approximate),
            ("opening_time", build.opening_time, build.opening_time_approximate),
            ("closing_time", build.closing_time, build.closing_time_approximate),
        ):
            display = "—"
            if value is not None:
                display = (
                    RecordMetric.render(value, MetricUnit.BLOCKS).display
                    if key == "volume"
                    else unit.text(value).resolve()
                )
                if approximate:
                    display = "≈" + display
            rows.setdefault(SEARCH_FIELDS[key].resolve(), []).append(display)
    lines: list[Text] = []
    for label, (first, second) in rows.items():
        if first != "—" or second != "—":
            lines.append(Text(t"{label}  {first} / {second}"))
    if lines:
        nodes.append(sl.paragraph(Text.join("\n", [Text(f"#{left.id} / #{right.id}"), *lines])))
    for build in (left, right):
        releases = ", ".join(map(str, build.version_ranges)) or build.version_spec
        tags = ", ".join(tag.name for tag in build.tags)
        details = " · ".join(item for item in (releases, tags) if item)
        if details:
            nodes.append(sl.note(truncate_display_text(f"#{build.id} {details}", 500)))
    return tuple(nodes)
