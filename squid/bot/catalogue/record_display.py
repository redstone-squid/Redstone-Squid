"""Shared record rows for catalogue browsing and search."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import KW_ONLY, dataclass
from functools import partial
from typing import override

import squid_ui as sl
from squid.bot.catalogue.build_label import build_label
from squid.bot.catalogue.build_records import HOLDER_LIMIT
from squid.bot.routes import AppNode, AppRequest
from squid.bot.ui import tr
from squid.core.catalogue.domain import FormalHeading
from squid.core.records.application.metrics import RecordMetric
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.domain.models import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.search.application.results import RecordSearchHit
from squid.core.vocabulary import BUILD_KINDS, VERSION_SCOPES
from squid_i18n import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target

type BuildOpener = Callable[[int, sl.PressEvent[AppRequest]], Awaitable[None]]


def record_result_line(record: PublicRecordSummary | RecordSearchHit) -> Text:
    """Show the deciding measurement and credit."""
    metrics = record.metrics
    timing = metrics.get("opening_time") or metrics.get("retraction_time")
    volume = metrics.get("volume")
    measures: dict[str, tuple[RecordMetric | None, ...]] = {
        RecordCriterion.FIRST: (metrics.get("completion_at"),),
        RecordCriterion.SMALLEST: (volume,),
        RecordCriterion.FASTEST: (timing,),
        RecordCriterion.FASTEST_SMALLEST: (volume, timing),
        RecordCriterion.SMALLEST_FASTEST: (timing, volume),
    }
    parts: list[sl.TextLike] = [m.display for m in measures.get(record.criterion, ()) if m is not None]
    holders = record.holders
    ids = record.holder_build_ids
    if len(ids) > 1:
        names = {holder.build_id: build_label(holder).resolve() for holder in holders}
        rows = [f"#{build_id} {names.get(build_id, '')}".rstrip() for build_id in ids[:HOLDER_LIMIT]]
        if len(ids) > HOLDER_LIMIT:
            remaining = len(ids) - HOLDER_LIMIT
            rows.append(tr(t"record-more-holders = {remaining} more holders").resolve())
        if parts:
            rows.insert(0, Text.join(" · ", parts).resolve())
        return Text.join("\n", rows)
    if holders and holders[0].creators:
        parts.append(", ".join(creator.name for creator in holders[0].creators))
    elif ids:
        parts.append(f"#{ids[0]}")
    elif isinstance(record, RecordSearchHit) and record.build_id:
        parts.append(f"#{record.build_id}")
    else:
        parts.append(tr(t"record-browse-no-holders = No build holds this record yet."))
    return Text.join(" · ", parts)


@dataclass(frozen=True, slots=True)
class RecordResults(sl.StatelessComponent[ComponentsV2Target, AppRequest]):
    """Record details shared by published records and search results."""

    heading: FormalHeading
    criterion: RecordCriterion
    holders: Sequence[int]
    open_build: BuildOpener
    _: KW_ONLY
    render_line: Callable[[str], sl.TextLike] = sl.plain
    build_kind: BuildKind | None = None
    release: str | None = None
    current_holder: int | None = None
    details: Sequence[AppNode] = ()

    @override
    def render(self) -> AppNode:
        scope = self.release or VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]
        return sl.section(
            sl.paragraph(self.render_line(self.heading.second_line)) if self.heading.second_line else None,
            sl.note(Text(t"{BUILD_KINDS[self.build_kind]} · {scope}") if self.build_kind else scope),
            sl.paragraph(_comparison_rule(self.criterion)),
            *self.details,
            *self._holder_controls(),
            title=sl.heading(self.render_line(self.heading.first_line)),
        )

    def _holder_controls(self) -> list[AppNode]:
        if not self.holders:
            return [sl.note(tr(t"record-browse-no-holders = No build holds this record yet."))]

        nodes: list[AppNode] = []
        if len(self.holders) > 1 and self.criterion is not RecordCriterion.FRONTIER:
            nodes.append(sl.note(tr(t"search-grouped-tied-holders = Builds sharing this record")))
        actions = [
            sl.action(
                tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                partial(self.open_build, build_id),
                key=f"holder-{build_id}",
            )
            for build_id in self.holders
            if build_id != self.current_holder
        ]
        if actions:
            nodes.append(sl.actions(*actions, key="record-holders", overflow="menu"))
        return nodes


def _comparison_rule(criterion: RecordCriterion) -> sl.TextLike:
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
