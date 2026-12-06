"""Concrete computation inputs detached from database sessions."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.models import BuildKind
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class PriorPublication:
    """What is published now, as far as working out an affected set needs.

    `live` holds every category with a current result. `memberships` holds, for
    each build the batch changes, the live categories it was a member of.
    """

    live: frozenset[ScopedCategory] = frozenset()
    memberships: Mapping[int, frozenset[ScopedCategory]] = field(default_factory=dict)
    region_queries: tuple[DoorRecordQuery, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordSnapshot:
    """In-memory inputs for one batch of one kind, retained only until publication.

    `sources` holds every approved candidate of the kind. A full batch recomputes
    every category in `version_ids` and retires live records in other versions.
    Otherwise the batch recomputes the categories that `changed_builds` can
    affect, plus `targets`. A backstop sets `expected_builds` to every build with
    pending work, so publication can tell expected differences from drift.

    Capture time supplies evaluation time so computation does not read the clock.
    """

    rules_revision_id: int
    kind: BuildKind
    version_ids: tuple[int | None, ...]
    sources: tuple[CandidateBuild, ...]
    requested: tuple[CategoryIdentity, ...]
    captured_at: datetime
    release_names: dict[int, str] = field(default_factory=dict)
    input_generation: int = 0
    full: bool = False
    changed_builds: frozenset[int] = frozenset()
    targets: frozenset[ScopedCategory] = frozenset()
    prior: PriorPublication = field(default_factory=PriorPublication)
    expected_builds: frozenset[int] | None = None
    bedrock_version_ids: frozenset[int] = frozenset()
    bedrock_pin: int | None = None
    java_pin: int | None = None

    def for_edition(self, edition: Edition) -> RecordSnapshot:
        """Partition inputs before deriving thresholds, projecting families or finding retirements."""

        def belongs(category: CategoryIdentity) -> bool:
            return category.edition == edition

        return replace(
            self,
            version_ids=tuple(
                version
                for version in self.version_ids
                if version is None or (version in self.bedrock_version_ids) == (edition == "Bedrock")
            ),
            sources=tuple(s.for_edition(edition) for s in self.sources if edition in s.editions),
            requested=tuple(c for c in self.requested if c.edition == edition),
            targets=frozenset(c for c in self.targets if belongs(c[1])),
            prior=PriorPublication(
                frozenset(c for c in self.prior.live if belongs(c[1])),
                {
                    id: frozenset(c for c in categories if belongs(c[1]))
                    for id, categories in self.prior.memberships.items()
                },
                tuple(query for query in self.prior.region_queries if query.edition == edition),
            ),
        )
