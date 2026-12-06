"""JSON-only messages between the API process and a range worker.

Tag filtering finishes in the parent transaction. Workers receive only
candidate arithmetic facts and cannot query the database or publish results.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from squid.core.door_ranges.application.analysis import DoorRangeQuery
from squid.core.records.application.doors.lines import DoorLineAnalysis, DoorSource
from squid.core.records.domain.regions.widths import DEFAULT_REGION_LIMITS, RegionAnalysisStatus, SmallestRegionAnalysis


class RangeWorkerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    query: DoorRangeQuery
    sources: Annotated[tuple[DoorSource, ...], Field(max_length=DEFAULT_REGION_LIMITS.candidates)]


RANGE_RESULT = TypeAdapter(DoorLineAnalysis)


def failed_analysis(status: RegionAnalysisStatus, diagnostic: str) -> DoorLineAnalysis:
    return DoorLineAnalysis(SmallestRegionAnalysis(status, diagnostic=diagnostic), ())
