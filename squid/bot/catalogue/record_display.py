"""Shared record rows for catalogue browsing and search."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import KW_ONLY
from functools import partial
from typing import override

import squid_ui as ui
from squid.bot.catalogue.build_label import build_reference
from squid.bot.catalogue.build_records import HOLDER_LIMIT
from squid.bot.routes import AppContent, AppNode, AppRequest
from squid.bot.ui import tr
from squid.core.builds.domain.models import BuildKind
from squid.core.catalogue.domain import FormalHeading
from squid.core.records.application.metrics import RecordMetric
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.domain.models import RecordCriterion, RecordVersionShortcut
from squid.core.search.application.results import RecordSearchHit
from squid.core.vocabulary import BUILD_KINDS, VERSION_SCOPES
from squid_i18n import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target

type BuildOpener = Callable[[int, ui.PressEvent[AppRequest]], Awaitable[None]]


def record_result_line(record: PublicRecordSummary | RecordSearchHit) -> tuple[Text, ...]:
    """Show the deciding measurement and credit, with one line per holder when there are several."""
    metrics = record.metrics
    timing = metrics.get("opening_time") or metrics.get("retraction_time") or metrics.get("speed")
    volume = metrics.get("volume")
    measures: dict[str, tuple[RecordMetric | None, ...]] = {
        RecordCriterion.FIRST: (metrics.get("completion_at"),),
        RecordCriterion.SMALLEST: (volume,),
        RecordCriterion.FASTEST: (timing,),
        RecordCriterion.FASTEST_SMALLEST: (volume, timing),
        RecordCriterion.SMALLEST_FASTEST: (timing, volume),
    }
    parts: list[ui.TextLike] = [m.display for m in measures.get(record.criterion, ()) if m is not None]
    holders = record.holders
    ids = record.holder_build_ids
    if len(ids) > 1:
        names = {holder.build_id: build_reference(holder) for holder in holders}
        rows = [
            Text(f"#{build_id} ") + names[build_id] if build_id in names else Text(f"#{build_id}")
            for build_id in ids[:HOLDER_LIMIT]
        ]
        if len(ids) > HOLDER_LIMIT:
            remaining = len(ids) - HOLDER_LIMIT
            rows.append(tr(t"record-more-holders = {remaining} more holders"))
        if parts:
            rows.insert(0, Text.join(" · ", parts))
        return tuple(rows)
    if holders and holders[0].creators:
        parts.append(", ".join(creator.name for creator in holders[0].creators))
    elif ids:
        parts.append(f"#{ids[0]}")
    elif isinstance(record, RecordSearchHit) and record.build_id:
        parts.append(f"#{record.build_id}")
    else:
        parts.append(tr(t"record-browse-no-holders = No build holds this record yet."))
    return (Text.join(" · ", parts),)


class RecordResults(ui.StatelessComponent[ComponentsV2Target, AppRequest]):
    """Record details shared by published records and search results."""

    heading: FormalHeading
    criterion: RecordCriterion
    holders: Sequence[int]
    open_build: BuildOpener
    _: KW_ONLY
    render_line: Callable[[str], ui.TextLike] = ui.plain
    build_kind: BuildKind | None = None
    release: str | None = None
    current_holder: int | None = None
    details: AppContent = ()

    @override
    def render(self) -> AppNode:
        scope = self.release or VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]
        return ui.section(
            ui.paragraph(self.render_line(self.heading.second_line)) if self.heading.second_line else None,
            ui.note(Text(t"{BUILD_KINDS[self.build_kind]} · {scope}") if self.build_kind else scope),
            ui.paragraph(_comparison_rule(self.criterion, self.build_kind)),
            *self.details,
            *self._holder_controls(),
            title=ui.heading(self.render_line(self.heading.first_line)),
        )

    def _holder_controls(self) -> AppContent:
        others = [build_id for build_id in self.holders if build_id != self.current_holder]
        return (
            not self.holders and ui.note(tr(t"record-browse-no-holders = No build holds this record yet.")),
            len(self.holders) > 1
            and self.criterion is not RecordCriterion.FRONTIER
            and ui.note(tr(t"search-grouped-tied-holders = Builds sharing this record")),
            bool(others)
            and ui.actions(
                *(
                    ui.action(
                        tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                        partial(self.open_build, build_id),
                    )
                    for build_id in others
                ),
                overflow="menu",
            ),
        )


def _comparison_rule(criterion: RecordCriterion, kind: BuildKind | None) -> ui.TextLike:
    if kind is BuildKind.FLYING_MACHINE:
        if criterion is RecordCriterion.SMALLEST:
            return tr(t"record-rule-smallest-flight = Lowest volume, then highest speed, then earliest completion.")
        if criterion is RecordCriterion.FASTEST:
            return tr(t"record-rule-fastest-flight = Highest speed, then lowest volume, then earliest completion.")
    match criterion:
        case RecordCriterion.FRONTIER:
            return tr(
                t"record-rule-frontier = The frontier shows the best speed-size trade-offs, including the smallest and fastest endpoints when their other measurement is unknown."
            )
        case RecordCriterion.FIRST:
            return tr(t"record-rule-first = Earliest known completion date.")
        case RecordCriterion.SMALLEST:
            return tr(t"record-rule-smallest = Lowest volume; earliest completion breaks a tie.")
        case RecordCriterion.FASTEST:
            return tr(t"record-rule-fastest = Fastest worst-case timing; earliest completion breaks a tie.")
        case RecordCriterion.FASTEST_SMALLEST:
            return tr(t"record-rule-fastest-smallest = Lowest volume, then fastest timing, then earliest completion.")
        case RecordCriterion.SMALLEST_FASTEST:
            return tr(t"record-rule-smallest-fastest = Fastest timing, then lowest volume, then earliest completion.")
