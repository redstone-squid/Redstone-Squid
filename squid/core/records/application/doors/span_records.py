"""Stored door records that cover many openings, and the port that reads them."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Self

from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName, FormattedTitle
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.spans import SpanFormula
from squid.core.records.domain import BuildKind
from squid.core.records.domain.build_records import BuildSpan
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult, DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan


@dataclass(frozen=True, slots=True)
class StoredSpanRecord:
    """A span record as last published. `release` is None for all-time."""

    id: int
    query: DoorRecordQuery
    span: OpeningSpan
    title: FormattedTitle
    result: DoorRegionResult
    formulas: tuple[SpanFormula, ...]
    release: RecordRelease | None
    changed_at: datetime
    retired: bool

    def display_name(self) -> CatalogueName:
        """The record's name in the viewer's title wording."""
        if (baseline := display_baseline.get()) is None:
            return self.title.render()
        return baseline.render(self.title, kind=BuildKind.DOOR, ids=self.query.restriction_ids, record_category=True)


@dataclass(frozen=True, slots=True)
class SpanWinner:
    """The winners of a span record at one of its openings, and their volume there."""

    build_ids: tuple[int, ...]
    volume: int | None


@dataclass(frozen=True, slots=True)
class WonSpan:
    """The part of a span record that one build wins."""

    record: StoredSpanRecord
    regions: tuple[DoorWinningRegion, ...]

    def implies(self, other: WonSpan) -> bool:
        """Whether winning this makes `other` go without saying.

        Beating every door at some sizes beats the narrower category there, and an all-time winner
        also wins the current release.
        """
        # A category is the same at every size, so any one size compares them.
        ours, theirs = (won.record.query.identity_for_opening((1, 1, 1)) for won in (self, other))
        return (
            (self.record.release is None or self.record.release == other.record.release)
            and (ours == theirs or ours.is_broader_than(theirs))
            and all(any(region.covers(narrower) for region in self.regions) for narrower in other.regions)
        )

    def covers(self, category: CategoryIdentity) -> bool:
        """Whether this wins the smallest record of a category at one size."""
        opening = category.shape.opening if isinstance(category.shape, DoorShape) else None
        if opening is None or not any(region.contains(opening) for region in self.regions):
            return False
        ours = self.record.query.identity_for_opening(opening)
        return ours == category or ours.is_broader_than(category)


@dataclass(frozen=True, slots=True)
class WonSpans:
    """Every span record one build wins part of, broadest categories first."""

    spans: tuple[WonSpan, ...] = ()

    @classmethod
    def from_records(cls, build_id: int, records: Iterable[StoredSpanRecord]) -> Self:
        won = (
            WonSpan(record, tuple(region for region in record.result.regions if build_id in region.holder_ids))
            for record in records
        )
        return cls(
            tuple(
                sorted(
                    won,
                    key=lambda span: (
                        span.record.release is not None,
                        len(span.record.query.restriction_ids),
                        span.record.span.sort_key,
                        span.record.id,
                    ),
                )
            )
        )

    def headlines(self) -> tuple[BuildSpan, ...]:
        """The spans that no other one implies."""
        kept: list[WonSpan] = []
        for span in self.spans:
            if any(other.implies(span) for other in kept):
                continue
            kept = [*(other for other in kept if not span.implies(other)), span]
        return tuple(
            BuildSpan(
                record.id,
                record.display_name(),
                record.query.edition,
                record.release,
                record.span,
                tuple(sorted(regions, key=lambda region: region.domain.origin)),
            )
            for record, regions in ((won.record, won.regions) for won in kept)
        )

    def covers(self, category: CategoryIdentity, *, all_time: bool, releases: Collection[int]) -> bool:
        """Whether these say all there is to say about holding a category's smallest record."""
        return any(
            span.covers(category)
            and (
                span.record.release is None
                if all_time
                else span.record.release is not None and set(releases) == {span.record.release.version_id}
            )
            for span in self.spans
        )


class SpanRecordReader(Protocol):
    async def get(self, record_id: int) -> StoredSpanRecord | None: ...

    async def current(self, queries: Iterable[DoorRecordQuery]) -> tuple[StoredSpanRecord, ...]:
        """The queries' current records: by height, by width, squares, then any size."""
        ...

    async def won_by(self, build_id: int) -> WonSpans:
        """The current records a build wins at some size; a build that is not approved wins none."""
        ...
