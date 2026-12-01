"""Rule-driven record domain primitives."""

from squid.core.records.domain.formatting import (
    DoorCategory,
    ExtenderCategory,
    FormattedTitle,
    RulesTitleFormatter,
    TitleFormatter,
)
from squid.core.records.domain.models import (
    BuildKind,
    Candidate,
    CandidateGap,
    RecordCriterion,
    RecordFact,
    RecordResolution,
    TimingMethod,
    TimingVariant,
    VersionScope,
)
from squid.core.records.domain.resolution import (
    reduce_timing_variants,
    resolve_fastest,
    resolve_fastest_smallest,
    resolve_first,
    resolve_smallest,
    resolve_smallest_fastest,
)

__all__ = [
    "BuildKind",
    "Candidate",
    "CandidateGap",
    "DoorCategory",
    "ExtenderCategory",
    "FormattedTitle",
    "RecordCriterion",
    "RecordFact",
    "RecordResolution",
    "RulesTitleFormatter",
    "TimingMethod",
    "TimingVariant",
    "TitleFormatter",
    "VersionScope",
    "reduce_timing_variants",
    "resolve_fastest",
    "resolve_fastest_smallest",
    "resolve_first",
    "resolve_smallest",
    "resolve_smallest_fastest",
]
