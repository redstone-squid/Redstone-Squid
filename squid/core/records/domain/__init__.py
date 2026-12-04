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
    RecordRelease,
    RecordResolution,
    RecordVersionShortcut,
    TimingMethod,
    TimingVariant,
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
    "RecordRelease",
    "RecordResolution",
    "RecordVersionShortcut",
    "RulesTitleFormatter",
    "TimingMethod",
    "TimingVariant",
    "TitleFormatter",
    "reduce_timing_variants",
    "resolve_fastest",
    "resolve_fastest_smallest",
    "resolve_first",
    "resolve_smallest",
    "resolve_smallest_fastest",
]
