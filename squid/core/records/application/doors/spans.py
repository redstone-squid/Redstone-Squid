"""Compute and name door records that cover many openings, such as the smallest 3 high door at every width."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from squid.core.builds.domain import STORED_DOOR_ORIENTATIONS
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.records.application.candidates import CandidateBuild, CandidateTag, door_category
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.opening_regions import analyze_door_regions, analyze_door_span
from squid.core.records.application.restrictions import (
    observed_limits,
    qualifies,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
)
from squid.core.records.domain import FormattedTitle, RecordVersionShortcut, TitleFormatter
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition


class SpanFormula(BaseModel):
    """One winning variant's opening and volume, in the variable names its submitter used."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    build_id: int
    variant_index: int = Field(validation_alias=AliasChoices("variant_index", "branch_index"))
    opening: str | None
    volume: str | None


@dataclass(frozen=True, slots=True)
class SpanAnalysis:
    span: OpeningSpan
    result: DoorRegionResult
    formulas: tuple[SpanFormula, ...]


@dataclass(frozen=True, slots=True)
class ComputedMultiSizeRecord:
    """The winners of one query within a span, ready to publish."""

    query: DoorRecordQuery
    version_id: int | None
    """The release the doors were compared at; None for all-time."""
    analysis: SpanAnalysis
    title: FormattedTitle

    @classmethod
    def name(
        cls,
        analysis: SpanAnalysis,
        query: DoorRecordQuery,
        version_id: int | None,
        types: Sequence[CandidateTag],
        restrictions: Sequence[CandidateTag],
        formatter: TitleFormatter,
    ) -> ComputedMultiSizeRecord:
        """Title the record from the tags that `query` selects."""
        category = formatter.format_door(
            replace(
                door_category(analysis.span.title_size, query.orientation, types, restrictions),
                expansion=next(
                    (tag.expansion for r in restrictions if (tag := OFFICIAL_TAGS.get(r.stable_key)) and tag.expansion),
                    None,
                ),
            )
        )
        if query.edition == "Bedrock":
            category = category.for_edition(query.edition)
        return cls(query, version_id, analysis, formatter.format_record(query.criterion, category))


def described_spans(source: CandidateBuild) -> set[OpeningSpan]:
    """The spans an expandable door's formulas describe; none for a fixed door."""
    if source.formulas is None:
        return set()
    variants = NormalizedExpansion.from_source(source.formulas).variants
    return {span for variant in variants if (span := OpeningSpan.from_branch(variant)) is not None}


def analyze_spans(sources: Sequence[CandidateBuild]) -> tuple[SpanAnalysis, ...]:
    """Compare `sources` over each span that one of their expandable doors describes."""
    documents = {s.candidate.build_id: s.formulas for s in sources if s.formulas is not None}
    spans = {span for source in sources for span in described_spans(source)}
    # Spans of any width and height differ only in depth, so one comparison answers them all.
    everywhere = analyze_door_regions(sources) if any(span.line is None for span in spans) else None
    analyses: list[SpanAnalysis] = []
    for span in sorted(spans, key=lambda s: (s.shape, s.size or 0, s.depth)):
        result = (
            analyze_door_span(sources, span)
            if everywhere is None or span.line is not None
            else everywhere.at_depth(span.depth)
        )
        winners = sorted(
            {
                (build_id, index)
                for region in result.regions
                for build_id, index in region.configurations
                if index is not None
            }
        )
        formulas = tuple(
            SpanFormula(
                build_id=build_id,
                variant_index=index,
                opening=variant.opening_formula(),
                volume=variant.volume_formula(),
            )
            for build_id, index in winners
            for variant in (documents[build_id].branches[index],)
        )
        analyses.append(SpanAnalysis(span, result, formulas))
    return tuple(analyses)


def compute_multi_size_records(
    snapshot: RecordSnapshot, edition: Edition, *, category_limit: int, formatter: TitleFormatter
) -> tuple[ComputedMultiSizeRecord, ...]:
    """Compare doors over every span in each category an expandable door enters.

    Only all-time and the edition's current release have these records. Results that could not be
    proven are included, so that publication can keep the last ones that were.
    """
    computed: list[ComputedMultiSizeRecord] = []
    pin = snapshot.bedrock_pin if edition == "Bedrock" else snapshot.java_pin
    for version_id in (None,) if pin is None else (None, pin):
        scope = RecordVersionShortcut.ALL_TIME if version_id is None else RecordVersionShortcut.UP_TO_DATE
        sources = tuple(s for s in snapshot.sources if version_id is None or version_id in s.version_ids)
        limits = observed_limits(sources)
        groups: dict[tuple[str, frozenset[int]], list[CandidateBuild]] = defaultdict(list)
        for source in sorted(sources, key=lambda s: s.candidate.build_id):
            if source.door is not None and source.door.orientation in STORED_DOOR_ORIENTATIONS:
                groups[source.door.orientation, frozenset(tag.id for tag in source.types)].append(source)
        for (orientation, pattern_ids), members in groups.items():
            # Bit i of each mask stands for members[i].
            per_tile = sum(1 << i for i, member in enumerate(members) if member.per_tile)
            tags = [{tag.id: tag for tag in member.restrictions} for member in members]
            meeting: dict[tuple[int, object], int] = {}
            seen: set[tuple[tuple[int, object], ...]] = set()
            # Different restriction combinations often have exactly the same entrants.
            analyzed: dict[int, tuple[SpanAnalysis, ...]] = {}
            for family in members:
                # Every door that describes a span brings its own categories, so the others add none.
                if not described_spans(family):
                    continue
                for restrictions in restriction_combinations(
                    restriction_choice_groups(family, limits), max_size=category_limit
                ):
                    choices = tuple((tag.id, tag.category_value) for tag in restrictions)
                    if choices in seen:
                        continue
                    seen.add(choices)
                    record_rebuild_checkpoint("comparing doors across sizes")
                    entrants = (1 << len(members)) - 1
                    if not any(tag.per_tile for tag in restrictions):
                        entrants &= ~per_tile
                    for choice, tag in zip(choices, restrictions, strict=True):
                        if choice not in meeting:
                            meeting[choice] = sum(
                                1 << i for i, own in enumerate(tags) if qualifies(own.get(tag.id), tag)
                            )
                        entrants &= meeting[choice]
                    if entrants not in analyzed:
                        analyzed[entrants] = analyze_spans([m for i, m in enumerate(members) if entrants >> i & 1])
                    query = DoorRecordQuery.model_validate(
                        {
                            "edition": edition,
                            "scope": scope,
                            "orientation": orientation,
                            "pattern_ids": pattern_ids,
                            "restriction_ids": frozenset(tag.id for tag in restrictions),
                            "restriction_values": restriction_values(restrictions),
                        }
                    )
                    computed.extend(
                        ComputedMultiSizeRecord.name(analysis, query, version_id, family.types, restrictions, formatter)
                        for analysis in analyzed[entrants]
                    )
    return tuple(computed)
