"""Rule-driven record domain primitives."""

from squid.core.records.domain.formatting import (
    DoorCategory,
    ExtenderCategory,
    FormattedTitle,
    RulesTitleFormatter,
    TitleFormatter,
)
from squid.core.records.domain.models import (
    RECORD_KINDS,
    Candidate,
    MissingFact,
    Ranking,
    RecordCriterion,
    RecordFact,
    RecordRelease,
    RecordVersionShortcut,
    TimingMethod,
    TimingVariant,
)
from squid.core.records.domain.ranking import (
    reduce_timing_variants,
    resolve_fastest,
    resolve_fastest_smallest,
    resolve_first,
    resolve_smallest,
    resolve_smallest_fastest,
)

__all__ = [
    "RECORD_KINDS",
    "Candidate",
    "DoorCategory",
    "ExtenderCategory",
    "FormattedTitle",
    "MissingFact",
    "Ranking",
    "RecordCriterion",
    "RecordFact",
    "RecordRelease",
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
