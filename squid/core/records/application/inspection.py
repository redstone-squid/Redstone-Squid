"""Diagnostics staff use to check published records."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from squid.core.builds.domain.models import BuildKind
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain import MissingFact, RecordCriterion, RecordFact
from squid.core.records.domain.frontier import Frontier
from squid.core.records.domain.models import RecomputeTarget


@dataclass(frozen=True, slots=True)
class RecordMissingFacts:
    """A published record that missing facts could change, and those facts."""

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    build_ids: tuple[int, ...]
    fields: tuple[RecordFact, ...]
    build_kind: BuildKind


@dataclass(frozen=True, slots=True)
class RecordNameDiagnostic:
    """A record name with unknown or contradictory tags."""

    record_id: int
    title: str
    diagnostics: tuple[dict[str, str | list[str]], ...]
    build_kind: BuildKind


@dataclass(frozen=True, slots=True)
class RecomputeItem:
    """One queued request, as stored in `record_recompute_queue`."""

    id: int
    kind: BuildKind
    target: RecomputeTarget
    build_id: int | None
    record_id: int | None
    reasons: tuple[str, ...]
    enqueued_at: datetime
    attempts: int
    last_error: str | None
    claimed: bool


@dataclass(frozen=True, slots=True)
class RecordDrift:
    """An audit difference: a title's scope the affected sets missed.

    `record_id` names the title and `version_id` the release, None for all-time.
    """

    id: int
    record_id: int
    version_id: int | None
    catalogue_name: CatalogueName | None
    run_id: int
    detected_at: datetime
    published: Mapping[str, object]
    computed: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class RecordInspection:
    """A fresh computation of one record compared with what is published.

    `computed_*` comes from current builds and is not published. Members are the
    builds in the record's category; `gained` and `lost` compare them with the
    stored membership index. A computed record without holders would retire.
    """

    record_id: int
    catalogue_name: CatalogueName | None
    published_holder_ids: tuple[int, ...]
    computed_holder_ids: tuple[int, ...]
    published_gaps: tuple[MissingFact, ...]
    computed_gaps: tuple[MissingFact, ...]
    members_gained: tuple[int, ...]
    members_lost: tuple[int, ...]
    published_frontier: Frontier | None = None
    computed_frontier: Frontier | None = None

    @property
    def matches(self) -> bool:
        return (
            self.published_holder_ids == self.computed_holder_ids
            and self.published_gaps == self.computed_gaps
            and self.published_frontier == self.computed_frontier
            and not self.members_gained
            and not self.members_lost
        )
