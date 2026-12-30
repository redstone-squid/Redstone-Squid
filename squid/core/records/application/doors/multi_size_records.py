"""Stored door records that cover many openings, and the port that reads them."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol, Self

from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName, FormattedTitle
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.spans import SpanFormula
from squid.core.records.domain import BuildKind
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.holdings import MultiSizeHolding, MultiSizeRecordRef
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult, DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan


def door_record_name(title: FormattedTitle, restriction_ids: Collection[int]) -> CatalogueName:
    """Render a door record's title in the viewer's title wording."""
    if (baseline := display_baseline.get()) is None:
        return title.render()
    return baseline.render(title, kind=BuildKind.DOOR, ids=restriction_ids, record_category=True)


@dataclass(frozen=True, slots=True)
class StoredMultiSizeRecord:
    """A multi-size record as last published. `release` is None for all-time."""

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
        return door_record_name(self.title, self.query.restriction_ids)

    def ref(self) -> MultiSizeRecordRef:
        return MultiSizeRecordRef(self.id, self.display_name(), self.query.edition, self.release, span=self.span)


@dataclass(frozen=True, slots=True)
class MultiSizeWinner:
    """The winners of a multi-size record at one of its openings, and their volume there."""

    build_ids: tuple[int, ...]
    volume: int | None


@dataclass(frozen=True, slots=True)
class MultiSizeWin:
    """The part of a multi-size record that one build wins."""

    record: StoredMultiSizeRecord
    regions: tuple[DoorWinningRegion, ...]
    category: CategoryIdentity
    """The record's category at an arbitrary size, which compares it with other records' categories."""

    @classmethod
    def from_record(cls, build_id: int, record: StoredMultiSizeRecord) -> Self:
        return cls(
            record,
            tuple(region for region in record.result.regions if build_id in region.holder_ids),
            record.query.identity_for_opening((1, 1, 1)),
        )

    def implies(self, other: MultiSizeWin) -> bool:
        """Whether winning this makes `other` go without saying.

        Beating every door at some sizes beats the narrower category there, and an all-time winner
        also wins the current release.
        """
        return (
            (self.record.release is None or self.record.release == other.record.release)
            and (self.category == other.category or self.category.is_broader_than(other.category))
            and all(any(region.covers(narrower) for region in self.regions) for narrower in other.regions)
        )

    def covers(self, category: CategoryIdentity) -> bool:
        """Whether this wins the smallest record of a category at one size."""
        opening = category.shape.opening if isinstance(category.shape, DoorShape) else None
        if opening is None or not any(region.contains(opening) for region in self.regions):
            return False
        ours = self.record.query.identity_for_opening(opening)
        return ours == category or ours.is_broader_than(category)

    def for_display(self, build_id: int) -> MultiSizeHolding:
        return MultiSizeHolding(
            self.record.id,
            self.record.display_name(),
            self.record.query.edition,
            self.record.release,
            span=self.record.span,
            regions=tuple(sorted(self.regions, key=lambda region: region.domain.origin)),
            build_id=build_id,
        )


@dataclass(frozen=True, slots=True)
class MultiSizeWins:
    """Multi-size records one build wins part of, broadest categories first."""

    build_id: int
    wins: tuple[MultiSizeWin, ...] = ()

    @classmethod
    def from_records(cls, build_id: int, records: Iterable[StoredMultiSizeRecord]) -> Self:
        return cls(
            build_id,
            tuple(
                sorted(
                    (MultiSizeWin.from_record(build_id, record) for record in records),
                    key=lambda won: (
                        won.record.release is not None,
                        len(won.record.query.restriction_ids),
                        won.record.span.sort_key,
                        won.record.id,
                    ),
                )
            ),
        )

    def headlines(self) -> Self:
        """Keep the wins that no other one implies."""
        kept: list[MultiSizeWin] = []
        for win in self.wins:
            if any(other.implies(win) for other in kept):
                continue
            kept = [*(other for other in kept if not win.implies(other)), win]
        return replace(self, wins=tuple(kept))

    def for_display(self) -> tuple[MultiSizeHolding, ...]:
        return tuple(win.for_display(self.build_id) for win in self.wins)

    def covers(self, category: CategoryIdentity, *, all_time: bool, releases: Collection[int]) -> bool:
        """Whether these say all there is to say about holding a category's smallest record."""
        return any(
            win.covers(category)
            and (
                win.record.release is None
                if all_time
                else win.record.release is not None and set(releases) == {win.record.release.version_id}
            )
            for win in self.wins
        )


class MultiSizeRecordReader(Protocol):
    async def get(self, record_id: int) -> StoredMultiSizeRecord | None: ...

    async def current(self, queries: Iterable[DoorRecordQuery]) -> tuple[StoredMultiSizeRecord, ...]:
        """The queries' current records: by height, by width, squares, then any size."""
        ...

    async def headlines(self, build_ids: Collection[int]) -> dict[int, MultiSizeWins]:
        """The current records each build wins at some size, without those another one implies.

        Builds that win none or are not approved are left out.
        """
        ...
