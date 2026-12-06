"""A title's published outcome in one scope, shared by publication and reads."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Self

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric
from squid.core.records.domain import BuildKind, CandidateGap, RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import FrontierPoint, FrontierResolution
from squid.core.records.domain.models import RecordRelease
from squid.core.versions.domain import Edition


class RecordStatus(StrEnum):
    """Whether a current result is settled; `UNRESOLVED` results have gaps."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class StandingHolder:
    """A build holding a title, with the measurements that won it."""

    build_id: int
    measurement: Mapping[str, object]
    """A metric snapshot: the fields `holder_metrics` renders, and `opening` and
    `configuration_ids` for an expandable door. A field is null when the winning
    configurations disagree on it."""


@dataclass(frozen=True, slots=True)
class StandingOutcome:
    """Who holds a title at a set of releases during a period.

    `history_complete` is false when an entrant has no completion date, so the
    reconstructed holder periods may be wrong. `frontier` holds the points of a
    frontier title. Its gaps are in `gaps`.
    """

    holders: tuple[StandingHolder, ...] = ()
    ties: tuple[int, ...] = ()
    gaps: tuple[CandidateGap, ...] = ()
    history_complete: bool = True
    frontier: FrontierResolution | None = None

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return tuple(holder.build_id for holder in self.holders)

    def payload(self) -> dict[str, object]:
        """The JSON form stored in `record_timeline_outcomes`, with gaps sorted."""
        payload: dict[str, object] = {
            "holders": [{"build_id": h.build_id, "measurements": [dict(h.measurement)]} for h in self.holders],
            "ties": list(self.ties),
            "gaps": sorted([gap.build_id, gap.field.value] for gap in self.gaps),
            "history_complete": self.history_complete,
        }
        if self.frontier is not None:
            payload["points"] = [
                {
                    "volume": p.volume,
                    "timings": list(p.timings),
                    "holders": list(p.holder_ids),
                    "ties": list(p.tied_ids),
                }
                for p in self.frontier.points
            ]
        return payload

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> Self:
        """Read a stored outcome. An empty payload is a retired standing."""
        holders: list[StandingHolder] = []
        for holder in payload.get("holders", ()):
            # Outcomes stored before f9725a71b keep one snapshot per winning
            # configuration. Keep only the measurements they agree on.
            first, *rest = holder["measurements"]
            agreed = {name: value for name, value in first.items() if all(s.get(name) == value for s in rest)}
            holders.append(StandingHolder(holder["build_id"], agreed))
        points = payload.get("points")
        return cls(
            tuple(holders),
            tuple(payload.get("ties", ())),
            tuple(CandidateGap(build_id, RecordFact(fact)) for build_id, fact in payload.get("gaps", ())),
            payload.get("history_complete", True),
            None
            if points is None
            else FrontierResolution(
                tuple(
                    FrontierPoint(p["volume"], tuple(p["timings"]), tuple(p["holders"]), tuple(p["ties"]))
                    for p in points
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class TitleStanding:
    """A title's result in one scope: all-time when `version_id` is None, otherwise one release.

    A retired standing has an empty outcome. `published_at` is set when the standing was
    read as Squid published it, and `previous_publication_at` names the last publication
    that still had holders in this scope.
    """

    title_id: int
    version_id: int | None
    category_id: int
    category: CategoryIdentity
    criterion: RecordCriterion
    outcome: StandingOutcome
    catalogue_name: CatalogueName | None = None
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    history: tuple[RecordHolderPeriod, ...] = ()
    published_at: datetime | None = None
    publication_baseline: bool = False
    retired_at: datetime | None = None
    previous_publication_at: datetime | None = None
    changed_at: datetime | None = None
    """When Squid last published a change to the title, in any scope."""
    release: RecordRelease | None = None
    holder_since: datetime | None = None
    """When the current holders' period began, from completion dates."""
    refresh_pending: bool = False
    """Whether the kind has queued work that could still change the standing."""

    @property
    def edition(self) -> Edition:
        return self.category.edition

    @property
    def build_kind(self) -> BuildKind:
        return self.category.kind

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return self.outcome.holder_build_ids

    @property
    def status(self) -> RecordStatus:
        return RecordStatus.UNRESOLVED if self.outcome.gaps else RecordStatus.RESOLVED

    @property
    def name(self) -> CatalogueName:
        """The catalogue name, which every standing read from storage has."""
        if self.catalogue_name is None:
            msg = "A record title has no name."
            raise DataIntegrityError(msg, context={"record_id": self.title_id})
        return self.catalogue_name


@dataclass(frozen=True, slots=True)
class RecordHolderPeriod:
    """A past or current holder period of a published record.

    `metrics` are the first holder's measurements from its current facts: each
    publication rewrites history, so past measurements are not kept.
    """

    build_ids: tuple[int, ...]
    held_from: datetime
    held_until: datetime | None
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    holders: tuple[RecordHolderSummary, ...] = ()
