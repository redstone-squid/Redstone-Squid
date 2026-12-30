"""A record's published result in one scope, shared by publication and reads."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Self

from squid.core.builds.domain.models import BuildKind
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric, holder_metrics
from squid.core.records.domain import MissingFact, Ranking, RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import Frontier, FrontierPoint
from squid.core.records.domain.models import RecordRelease
from squid.core.versions.domain import Edition


class RecordStatus(StrEnum):
    """Whether a current result is settled; `UNRESOLVED` results have gaps."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class RecordResult:
    """A ranking of builds with what to show for it, at a set of releases during a period.

    `history_complete` is false when an entrant has no completion date, so the
    reconstructed holder periods may be wrong. `frontier` holds the points of a
    frontier record. Its gaps are in `ranking`.
    """

    ranking: Ranking = Ranking()
    measurements: Mapping[int, Mapping[str, object]] = field(default_factory=dict)
    """The metric snapshot of each holder that has one: the fields `holder_metrics` renders, and `opening` and
    `configuration_ids` for an expandable door. A field is null when the winning
    configurations disagree on it."""
    history_complete: bool = True
    frontier: Frontier | None = None

    def metrics(self, kind: str, build_id: int | None = None) -> dict[str, RecordMetric]:
        """Render the measurements of `build_id`, by default the first holder. Without holders there are none."""
        if build_id is None:
            build_id = next(iter(self.ranking.holder_ids), None)
        return {} if build_id is None else holder_metrics(kind, self.measurements.get(build_id, {}))

    def payload(self) -> dict[str, object]:
        """The JSON form stored in `record_timeline_outcomes`, with gaps sorted."""
        ranking = self.ranking
        payload: dict[str, object] = {
            "holders": [
                {"build_id": id_, "measurements": [dict(self.measurements.get(id_, {}))]} for id_ in ranking.holder_ids
            ],
            "ties": list(ranking.tied_ids),
            "gaps": sorted([gap.build_id, gap.field.value] for gap in ranking.gaps),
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
        """Read a stored result. An empty payload is a retired result."""
        measurements: dict[int, Mapping[str, object]] = {}
        for holder in payload.get("holders", ()):
            # Results stored before f9725a71b keep one snapshot per winning
            # configuration. Keep only the measurements they agree on.
            first, *rest = holder["measurements"]
            if agreed := {name: value for name, value in first.items() if all(s.get(name) == value for s in rest)}:
                measurements[holder["build_id"]] = agreed
        points = payload.get("points")
        return cls(
            Ranking(
                tuple(holder["build_id"] for holder in payload.get("holders", ())),
                tuple(payload.get("ties", ())),
                tuple(MissingFact(build_id, RecordFact(fact)) for build_id, fact in payload.get("gaps", ())),
            ),
            measurements,
            payload.get("history_complete", True),
            None
            if points is None
            else Frontier(
                tuple(
                    FrontierPoint(p["volume"], tuple(p["timings"]), tuple(p["holders"]), tuple(p["ties"]))
                    for p in points
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class RecordInScope:
    """A record's result in one scope: all-time when `version_id` is None, otherwise one release.

    A retired result has an empty ranking. `published_at` is set when the result was
    read as Squid published it, and `previous_publication_at` names the last publication
    that still had holders in this scope.
    """

    record_id: int
    version_id: int | None
    category_id: int
    category: CategoryIdentity
    criterion: RecordCriterion
    result: RecordResult
    catalogue_name: CatalogueName | None = None
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    history: tuple[RecordHolderPeriod, ...] = ()
    published_at: datetime | None = None
    publication_baseline: bool = False
    retired_at: datetime | None = None
    previous_publication_at: datetime | None = None
    changed_at: datetime | None = None
    """When Squid last published a change to the record, in any scope."""
    release: RecordRelease | None = None
    holder_since: datetime | None = None
    """When the current holders' period began, from completion dates."""
    refresh_pending: bool = False
    """Whether the kind has queued work that could still change the result."""

    @property
    def edition(self) -> Edition:
        return self.category.edition

    @property
    def build_kind(self) -> BuildKind:
        return self.category.kind

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return self.result.ranking.holder_ids

    @property
    def status(self) -> RecordStatus:
        return RecordStatus.UNRESOLVED if self.result.ranking.gaps else RecordStatus.RESOLVED

    @property
    def name(self) -> CatalogueName:
        """The catalogue name, which every result read from storage has."""
        if self.catalogue_name is None:
            msg = "A record has no name."
            raise DataIntegrityError(msg, context={"record_id": self.record_id})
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
