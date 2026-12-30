"""Replay smallest-door results on the catalogue inputs captured by a baseline checkout."""

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, TypeAdapter, field_validator

from squid.core.records.application.candidates import CandidateTag
from squid.core.records.application.computation.calculator import RecordCalculator
from squid.core.records.application.computation.snapshots import PriorPublication, RecordSnapshot
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.domain import MissingFact, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.versions.domain import Edition

_SNAPSHOT = TypeAdapter(RecordSnapshot)


@dataclass(frozen=True)
class SmallestHolder:
    build_id: int
    volume: int | None


@dataclass(frozen=True)
class SmallestOutcome:
    holders: tuple[SmallestHolder, ...]
    ties: tuple[int, ...]
    gaps: tuple[MissingFact, ...]


@dataclass(frozen=True)
class SmallestResult:
    category: CategoryIdentity
    version_id: int | None
    outcome: SmallestOutcome


@dataclass(frozen=True)
class ResultChange:
    category: CategoryIdentity
    version_id: int | None
    before: SmallestOutcome | None
    after: SmallestOutcome | None


def smallest_results(snapshot: RecordSnapshot, calculator: RecordCalculator) -> tuple[SmallestResult, ...]:
    rows: list[SmallestResult] = []
    editions: tuple[Edition, ...] = ("Java", "Bedrock")
    for edition in editions:
        plan = calculator.planner.plan(snapshot, edition)
        for release_group in plan.release_groups:
            for category, results in calculator.rank_release_group(
                plan, release_group, only=RecordCriterion.SMALLEST, history=False
            ):
                if not isinstance(category.shape, DoorShape) or category.shape.opening is None:
                    continue
                for result in results:
                    measurements = []
                    candidates = {c.build_id: c for c in result.category.candidates}
                    for build_id in sorted(result.ranking.holder_ids):
                        volume = metric_snapshot(result, candidates[build_id]).get("volume")
                        measurements.append(SmallestHolder(build_id, volume if isinstance(volume, int) else None))
                    outcome = SmallestOutcome(
                        tuple(measurements),
                        tuple(sorted(result.ranking.tied_ids)),
                        tuple(sorted(result.ranking.gaps, key=lambda gap: (gap.build_id, gap.field))),
                    )
                    versions = (None,) if release_group.releases is None else sorted(release_group.releases)
                    rows.extend(SmallestResult(category, version, outcome) for version in versions)
    return tuple(rows)


class RulesReview(BaseModel):
    """One file carries the baseline results together with the inputs used to calculate them."""

    schema_version: Literal[1]
    snapshot: RecordSnapshot
    baseline: tuple[SmallestResult, ...]

    @field_validator("snapshot", mode="before")
    @classmethod
    def restore_numeric_tags(cls, data: object) -> RecordSnapshot:
        if isinstance(data, RecordSnapshot):
            return data
        # Python-mode validation preserves numeric-looking strings verbatim.
        snapshot = _SNAPSHOT.validate_python(data)

        # JSON strings carry both decimal and text tag values. The tag definition disambiguates them.
        def restore(tag: CandidateTag) -> CandidateTag:
            if tag.value_type != "numeric":
                return tag
            return replace(
                tag,
                assigned_value=Decimal(tag.assigned_value)
                if isinstance(tag.assigned_value, str)
                else tag.assigned_value,
                category_value=Decimal(tag.category_value)
                if isinstance(tag.category_value, str)
                else tag.category_value,
            )

        return replace(
            snapshot,
            sources=tuple(
                replace(
                    source,
                    types=tuple(map(restore, source.types)),
                    restrictions=tuple(map(restore, source.restrictions)),
                )
                for source in snapshot.sources
            ),
        )

    @classmethod
    def capture(cls, snapshot: RecordSnapshot, calculator: RecordCalculator) -> Self:
        # Current results and regional publications do not participate in point ranking.
        inputs = replace(snapshot, prior=PriorPublication())
        return cls(schema_version=1, snapshot=inputs, baseline=smallest_results(inputs, calculator))

    def changes(self, calculator: RecordCalculator) -> tuple[ResultChange, ...]:
        previous = {(s.category, s.version_id): s.outcome for s in self.baseline}
        current = {(s.category, s.version_id): s.outcome for s in smallest_results(self.snapshot, calculator)}
        return tuple(
            ResultChange(category, version, previous.get((category, version)), current.get((category, version)))
            for category, version in sorted(previous.keys() | current.keys(), key=lambda key: (key[0], key[1] or 0))
            if previous.get((category, version)) != current.get((category, version))
        )
