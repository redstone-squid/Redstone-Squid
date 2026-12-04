"""Domain events published with record results."""

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import ClassVar

from squid.core.records.domain.frontier import FrontierPoint, timing_rank, volume_rank


@dataclass(frozen=True, slots=True)
class PublishedPerformance:
    """The measured volume and ranked timings of a frontier performance."""

    volume: int | None
    timings: tuple[int | None, ...]

    def dominates(self, other: PublishedPerformance) -> bool:
        return (
            self != other
            and volume_rank(self.volume) <= volume_rank(other.volume)
            and timing_rank(self.timings) <= timing_rank(other.timings)
        )


class FrontierGainKind(StrEnum):
    IMPROVED = "improved"
    RESTORED = "restored"
    ATTRIBUTED = "attributed"


@dataclass(frozen=True, slots=True)
class FrontierGain:
    """A holder's published achievement, including any performances it displaced."""

    build_id: int
    kind: FrontierGainKind
    point: PublishedPerformance
    displaced: tuple[PublishedPerformance, ...] = ()

    @classmethod
    def compare(
        cls,
        previous: Sequence[FrontierPoint],
        current: Sequence[FrontierPoint],
        previous_eligible: Iterable[tuple[int, int | None, tuple[int | None, ...]]],
    ) -> tuple[FrontierGain, ...]:
        """Classify a gain from the previous publication, including its beaten entrants."""
        old = {PublishedPerformance(point.volume, point.timings): set(point.holder_ids) for point in previous}
        new = {PublishedPerformance(point.volume, point.timings): set(point.holder_ids) for point in current}
        entrants = {
            (build_id, PublishedPerformance(volume, timings)) for build_id, volume, timings in previous_eligible
        }
        removed = tuple(point for point in old if point not in new)
        gains: list[FrontierGain] = []
        for point, holders in new.items():
            displaced = tuple(former for former in removed if point.dominates(former))
            for build_id in sorted(holders - old.get(point, set())):
                if point in old:
                    kind = FrontierGainKind.ATTRIBUTED
                elif (build_id, point) in entrants:
                    kind = FrontierGainKind.RESTORED
                else:
                    kind = FrontierGainKind.IMPROVED
                gains.append(cls(build_id, kind, point, displaced))
        return tuple(gains)


class RecordChangeKind(StrEnum):
    """How a title changed in a published batch, in some scope.

    `appeared` is a title's first standing, `revived` a retired title's new one,
    `holders_changed` a standing whose holders changed, and `retired` a scope that
    lost its last competitor.
    """

    APPEARED = "appeared"
    REVIVED = "revived"
    HOLDERS_CHANGED = "holders_changed"
    RETIRED = "retired"
    FRONTIER_CHANGED = "frontier_changed"


@dataclass(frozen=True, slots=True)
class RecordChange:
    """How a title's standing changed at some releases, or at all-time when `releases` is None."""

    record_id: int
    kind: RecordChangeKind
    previous_holder_ids: tuple[int, ...]
    holder_ids: tuple[int, ...]
    frontier_gains: tuple[FrontierGain, ...] = ()
    releases: tuple[int, ...] | None = None

    def payload(self) -> dict[str, object]:
        return {
            "record_id": self.record_id,
            "releases": None if self.releases is None else list(self.releases),
            "change": self.kind.value,
            "previous_holder_ids": list(self.previous_holder_ids),
            "holder_ids": list(self.holder_ids),
            **({"frontier_gains": [asdict(gain) for gain in self.frontier_gains]} if self.frontier_gains else {}),
        }


@dataclass(frozen=True, slots=True)
class RecordRunPublished:
    """A batch changed the holders or liveness of some titles.

    Frontier improvements can announce new measurements for an existing holder.
    A baseline batch, the first after records are rebuilt from nothing, sends no
    notifications.
    """

    event_type: ClassVar[str] = "record_run.published"
    aggregate_kind: ClassVar[str] = "record_run"
    # Version 2 names titles and the releases each change covers.
    schema_version: ClassVar[int] = 2

    aggregate_id: int
    build_kind: str
    changes: tuple[RecordChange, ...]
    baseline: bool = False

    def payload(self) -> dict[str, object]:
        return {
            "build_kind": self.build_kind,
            "baseline": self.baseline,
            "changes": [change.payload() for change in self.changes],
        }
