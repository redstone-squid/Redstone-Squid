"""Concrete computation inputs detached from database sessions."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.domain.categories import CategoryIdentity, CategoryShape, ScopedCategory
from squid.core.versions.domain import Edition

type Limit = tuple[int, str]
"""A restriction tag ID and a serialized value some build in the scope has."""


@dataclass(frozen=True, slots=True)
class LiveGroup:
    """Published categories that differ only in which restrictions they ask for.

    There are hundreds of these where there are around 100,000 categories.
    """

    edition: Edition
    shape: CategoryShape
    limits: frozenset[Limit]
    scopes: frozenset[int | None]
    """The version scopes where at least one of the categories has a current result."""
    category_ids: tuple[int, ...] = field(default=(), compare=False)


@dataclass(frozen=True, slots=True)
class PriorPublication:
    """What is published now, as far as working out an affected set needs.

    `memberships` holds, for each build the batch changes, the live categories it was a
    member of. `live_groups` summarizes the categories with a current result. `live` names
    them all in a full batch. Otherwise it only has to name those whose size or limits no
    build has any more (see `unheld_groups`), and `live_groups` is empty in a full batch.
    """

    live: frozenset[ScopedCategory] = frozenset()
    live_groups: tuple[LiveGroup, ...] = ()
    memberships: Mapping[int, frozenset[ScopedCategory]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordSnapshot:
    """In-memory inputs for one batch of one kind, retained only until publication.

    `sources` holds every approved candidate of the kind. A full batch recomputes
    every category in `version_ids` and retires live records in other versions.
    Otherwise the batch recomputes the categories that `changed_builds` can
    affect, plus `targets`. An audit sets `expected_builds` to every build with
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
        """Partition inputs before deriving limits, projecting families or finding retirements."""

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
                tuple(group for group in self.prior.live_groups if group.edition == edition),
                {
                    id: frozenset(c for c in categories if belongs(c[1]))
                    for id, categories in self.prior.memberships.items()
                },
            ),
        )
