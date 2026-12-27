"""Stored door records that cover many openings, and the port that reads them."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.catalogue.domain.titles import CatalogueName, FormattedTitle
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.spans import SpanFormula
from squid.core.records.domain import BuildKind
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult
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


class SpanRecordReader(Protocol):
    async def get(self, record_id: int) -> StoredSpanRecord | None: ...

    async def current(self, queries: Iterable[DoorRecordQuery]) -> tuple[StoredSpanRecord, ...]:
        """The queries' current records: by height, by width, squares, then any size."""
        ...
