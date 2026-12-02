"""Published records associated with a catalogue build."""

from dataclasses import dataclass
from datetime import datetime

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.frontier import FrontierPeriod, FrontierPoint
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class BuildRecord:
    """A record a build holds or held; `retired` means no build competes for it any more."""

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    since: datetime | None
    edition: Edition
    version_id: int | None = None
    release: str | None = None
    retired: bool = False
    until: datetime | None = None
    frontier_points: tuple[FrontierPoint, ...] = ()
    frontier_history: tuple[FrontierPeriod, ...] = ()


@dataclass(frozen=True, slots=True)
class BuildRecords:
    held: tuple[BuildRecord, ...] = ()
    former: tuple[BuildRecord, ...] = ()
    tied: tuple[BuildRecord, ...] = ()
