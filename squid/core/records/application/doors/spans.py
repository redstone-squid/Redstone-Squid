"""Compute and name door records that cover many openings, such as the smallest 3 high door at every width."""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.records.application.candidates import CandidateBuild, door_category
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.opening_regions import analyze_door_span
from squid.core.records.application.restrictions import matching_restrictions
from squid.core.records.domain import FormattedTitle, TitleFormatter
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.tags.official import OFFICIAL_TAGS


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

    analysis: SpanAnalysis
    title: FormattedTitle

    @classmethod
    def name(
        cls, analysis: SpanAnalysis, query: DoorRecordQuery, entrant: CandidateBuild, formatter: TitleFormatter
    ) -> ComputedMultiSizeRecord:
        """Title the record from any door that competes in `query`, since all of them carry its tags."""
        entrant = entrant.for_edition(query.edition)
        values = {tag: (operator, value) for tag, operator, value in query.restriction_values}
        restrictions = matching_restrictions(
            {tag.id: tag for tag in entrant.restrictions}, sorted(query.restriction_ids), values
        )
        assert entrant.door is not None
        assert restrictions is not None, "An entrant has every restriction of its query."

        category = formatter.format_door(
            replace(
                door_category(analysis.span.title_size, entrant.door.orientation, entrant.types, restrictions),
                expansion=next(
                    (tag.expansion for r in restrictions if (tag := OFFICIAL_TAGS.get(r.stable_key)) and tag.expansion),
                    None,
                ),
            )
        )
        if query.edition == "Bedrock":
            category = category.for_edition(query.edition)
        return cls(analysis, formatter.format_record(query.criterion, category))


def analyze_spans(sources: Sequence[CandidateBuild], everywhere: DoorRegionResult) -> tuple[SpanAnalysis, ...]:
    """Compare `sources` over each span that one of their expandable doors describes.

    `everywhere` is their comparison at every opening, which already answers spans of any size.
    """
    documents = {s.candidate.build_id: s.formulas for s in sources if s.formulas is not None}
    spans = {
        span
        for source in sources
        if source.formulas is not None
        for variant in NormalizedExpansion.from_source(source.formulas).variants
        if (span := OpeningSpan.from_branch(variant)) is not None
    }
    analyses: list[SpanAnalysis] = []
    for span in sorted(spans, key=lambda s: (s.shape, s.size or 0, s.depth)):
        result = everywhere.at_depth(span.depth) if span.line is None else analyze_door_span(sources, span)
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
