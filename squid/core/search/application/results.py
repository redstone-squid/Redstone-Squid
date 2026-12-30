"""Search results. Record hits carry holder summaries from the records application."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from re import fullmatch
from typing import Literal, Self, override

from squid.core.builds.domain.openings import Opening
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.pagination import PageAnchor
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric
from squid.core.records.application.read_models import VolumeRange
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.search.domain import QueryClause, SearchEvidence, SearchMatch, SearchQuery, SearchScope
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class RecordDocumentKey:
    """A record title's search document.

    Search indexes each title at all-time, as `record:<title ID>`. A release an alias
    targets has its own document, `record:<title ID>@<version ID>`, only where its
    holders differ; otherwise the all-time document lists it in `record_version`.
    """

    record_id: int
    version_id: int | None = None

    @classmethod
    def parse(cls, key: str) -> Self | None:
        """Read a key, or return None when it is not a record document's."""
        match = fullmatch(r"record:([0-9]{1,18})(?:@([0-9]{1,5}))?", key)
        if match is None:
            return None
        record_id, version_id = match.groups()
        return cls(int(record_id), int(version_id) if version_id is not None else None)

    @override
    def __str__(self) -> str:
        scope = "" if self.version_id is None else f"@{self.version_id}"
        return f"record:{self.record_id}{scope}"


@dataclass(frozen=True, slots=True)
class RecordVariant:
    """Another record in a result's family, with other restrictions or at another release."""

    record_id: int
    catalogue_name: CatalogueName
    release: RecordRelease | None


@dataclass(frozen=True, slots=True)
class RecordSearchHit:
    """A record search result in one scope. `source_id` is a `RecordDocumentKey`."""

    source_id: str
    catalogue_name: CatalogueName
    build_id: int
    build_title: str
    criterion: RecordCriterion
    score: float | None = None
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    """The measurements of `build_id`'s holder."""
    holder_build_ids: tuple[int, ...] = ()
    holders: tuple[RecordHolderSummary, ...] = ()
    matched_holder_id: int | None = None
    matched: bool = True
    evidence: SearchEvidence = field(default_factory=SearchEvidence)
    """The values that made this hit match."""
    retired: bool = False
    """A retired record has no competitors and no holders; only a `record_state` query finds it."""
    release: RecordRelease | None = None
    """The release the hit is read at, or None for all-time. A hit with the same holders in both
    is read at the release only when the query names it."""
    edition: Edition = "Java"
    variants: tuple[RecordVariant, ...] = ()
    """The plainest other matches of its family, when the request collapses them."""
    more_variants: bool = False
    resource_kind: Literal["record"] = field(default="record", init=False)

    @property
    def record_id(self) -> int:
        key = RecordDocumentKey.parse(self.source_id)
        if key is None:
            msg = f"Not a record document key: {self.source_id!r}"
            raise DataIntegrityError(msg)
        return key.record_id


@dataclass(frozen=True, slots=True)
class BuildSearchHit:
    """A build search result."""

    source_id: str
    catalogue_name: CatalogueName
    status: str
    description: str | None = None
    score: float | None = None
    tags: tuple[str, ...] = ()
    records: tuple[RecordSearchHit, ...] = ()
    matches: tuple[SearchMatch, ...] = ()
    evidence: SearchEvidence = field(default_factory=SearchEvidence)
    """The values that made this hit match."""
    dimensions: tuple[int | None, int | None, int | None] = (None, None, None)
    """Width, height, and depth in blocks; None marks an unknown dimension."""
    ai_generated: bool = False
    given_name: str | None = None
    remaining_records: int = 0
    resource_kind: Literal["build"] = field(default="build", init=False)

    @property
    def holds_record(self) -> bool:
        """Whether the build holds a record. Only results grouped by build load their records."""
        return bool(self.records or self.remaining_records)


@dataclass(frozen=True, slots=True)
class MetadataSearchHit:
    """A tag or version search result."""

    source_id: str
    title: str
    metadata_kind: str
    slug: str | None = None
    description: str | None = None
    score: float | None = None
    aliases: tuple[str, ...] = ()
    matches: tuple[SearchMatch, ...] = ()
    evidence: SearchEvidence = field(default_factory=SearchEvidence)
    """The values that made this hit match."""
    resource_kind: Literal["metadata"] = field(default="metadata", init=False)


@dataclass(frozen=True, slots=True)
class SpanRange:
    """Sizes a door wins. `volume` is the door's there, or at the searched size alone."""

    region: DoorWinningRegion
    holders: tuple[RecordHolderSummary, ...] = ()
    volume: VolumeRange | None = None


@dataclass(frozen=True, slots=True)
class MultiSizeSearchHit:
    """A door record that covers many sizes, with the ranges that answer the search.

    A search for one size sets `opening` and has only the range that includes it, with the volume
    there, or no range when nobody wins that size.
    """

    source_id: str
    catalogue_name: CatalogueName
    span: OpeningSpan
    edition: Edition = "Java"
    release: RecordRelease | None = None
    opening: Opening | None = None
    ranges: tuple[SpanRange, ...] = ()
    remaining_ranges: int = 0
    score: float | None = None
    evidence: SearchEvidence = field(default_factory=SearchEvidence)
    """The values that made this hit match."""
    variants: tuple[RecordVariant, ...] = ()
    """The plainest other matches of its family, when the request collapses them."""
    more_variants: bool = False
    resource_kind: Literal["span"] = field(default="span", init=False)

    @property
    def record_id(self) -> int:
        return int(self.source_id)


type SearchHit = RecordSearchHit | MultiSizeSearchHit | BuildSearchHit | MetadataSearchHit


@dataclass(frozen=True, slots=True)
class SearchPage:
    """One page of search results with offset-based navigation.

    Relevance order does not follow resource IDs, so neighbouring pages use offsets.
    For ranked searches, total counts the collected candidates, which may be fewer
    than all documents matching the query.
    """

    hits: tuple[SearchHit, ...]
    total: int
    next: PageAnchor | None
    prev: PageAnchor | None
    warnings: tuple[str, ...] = ()
    offset: int | None = None
    clauses: tuple[QueryClause, ...] = ()
    """The clauses of `SearchRequest.query`; empty when the request supplied a parsed query."""
    query: SearchQuery = SearchQuery(None, "")
    total_is_bounded: bool = False
    """Whether `total` is a lower bound: ranking limited the candidates or counting stopped early."""
    records_indexing: bool = False
    counts: dict[SearchScope, int | None] | None = None
    distributions: dict[str, list[tuple[int, int, int]]] | None = None
