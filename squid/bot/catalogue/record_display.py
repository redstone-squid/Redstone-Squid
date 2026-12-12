"""Shared record rows for catalogue browsing and search."""

from collections.abc import Awaitable, Callable, Sequence
from functools import partial

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_label
from squid.bot.catalogue.standings import HOLDER_LIMIT
from squid.bot.ui import tr
from squid.core.catalogue.domain import FormalHeading
from squid.core.records.application.metrics import RecordMetric
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.domain.models import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.search.application.results import RecordSearchHit
from squid.core.vocabulary import BUILD_KINDS, VERSION_SCOPES
from squid_i18n import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target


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


def record_standings(
    heading: FormalHeading,
    criterion: RecordCriterion,
    holders: Sequence[int],
    open_build: Callable[[int, sl.PressEvent], Awaitable[None]],
    *,
    render_line: Callable[[str], sl.TextLike] = sl.plain,
    build_kind: BuildKind | None = None,
    release: str | None = None,
    current_holder: int | None = None,
    details: Sequence[sl.LayoutNode[ComponentsV2Target, sd.Request]] = (),
) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
    """Show the record and its holders, with room for publication or search details."""
    scope = release or VERSION_SCOPES[RecordVersionShortcut.ALL_TIME]
    others = tuple(build_id for build_id in holders if build_id != current_holder)
    return sl.section(
        sl.paragraph(render_line(heading.second_line)) if heading.second_line else None,
        sl.note(Text(t"{BUILD_KINDS[build_kind]} · {scope}") if build_kind else scope),
        sl.paragraph(_comparison_rule(criterion)),
        *details,
        sl.note(tr(t"search-grouped-tied-holders = Builds sharing this record"))
        if len(holders) > 1 and criterion is not RecordCriterion.FRONTIER
        else None,
        sl.actions(
            *(
                sl.action(
                    tr(t"record-browse-open-holder = Open build #{build_id!s}"),
                    partial(open_build, build_id),
                    key=f"holder-{build_id}",
                )
                for build_id in others
            ),
            key="record-holders",
            overflow="menu",
        )
        if others
        else None,
        sl.note(tr(t"record-browse-no-holders = No build holds this record yet.")) if not holders else None,
        title=sl.heading(render_line(heading.first_line)),
    )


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
