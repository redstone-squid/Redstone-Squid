"""Compute and name door records that cover many openings, such as the smallest 3 high door at every width."""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from pydantic import BaseModel, ConfigDict

from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.catalogue.domain import TitleTag
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.opening_regions import analyze_door_span
from squid.core.records.application.restrictions import matching_restrictions
from squid.core.records.domain import FormattedTitle, TitleFormatter
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.tags.domain.official import Trait
from squid.core.tags.official import OFFICIAL_TAGS


class SpanFormula(BaseModel):
    """One winning variant's opening and volume, in the variable names its submitter used."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    build_id: int
    branch_index: int
    opening: str | None
    volume: str | None


@dataclass(frozen=True, slots=True)
class SpanAnalysis:
    span: OpeningSpan
    result: DoorRegionResult
    formulas: tuple[SpanFormula, ...]


@dataclass(frozen=True, slots=True)
class ComputedDoorSpan:
    """The winners of one query within a span, ready to publish."""

    analysis: SpanAnalysis
    title: FormattedTitle

    @classmethod
    def name(
        cls, analysis: SpanAnalysis, query: DoorRecordQuery, entrant: CandidateBuild, formatter: TitleFormatter
    ) -> ComputedDoorSpan:
        """Title the record from any door that competes in `query`, since all of them carry its tags."""
        entrant = entrant.for_edition(query.edition)
        values = {tag: (operator, value) for tag, operator, value in query.restriction_values}
        restrictions = matching_restrictions(
            {tag.id: tag for tag in entrant.restrictions}, sorted(query.restriction_ids), values
        )
        assert entrant.door is not None
        assert restrictions is not None, "An entrant has every restriction of its query."

        def terms(kind: str) -> tuple[TitleTag, ...]:
            return tuple(tag.title_tag() for tag in restrictions or () if tag.restriction_type == kind)

        category = formatter.format_door(
            replace(
                entrant.door,
                size=analysis.span.title_size,
                expansion=next(
                    (tag.expansion for r in restrictions if (tag := OFFICIAL_TAGS.get(r.stable_key)) and tag.expansion),
                    None,
                ),
                wiring_restrictions=terms("wiring-placement"),
                animated_restrictions=terms("animated"),
                component_restrictions=terms("component"),
                miscellaneous_restrictions=terms("miscellaneous"),
            )
        )
        if query.edition == "Bedrock":
            category = category.for_edition(query.edition)
        return cls(analysis, formatter.format_record(query.criterion, category))


def analyze_spans(sources: Sequence[CandidateBuild], everywhere: DoorRegionResult) -> tuple[SpanAnalysis, ...]:
    """Compare `sources` over each span that one of their expandable doors describes.

    Tileable doors start no span: five tiles side by side aren't a 5-wide door.

    `everywhere` is their comparison at every opening, which already answers spans of any size.
    """
    documents = {s.candidate.build_id: s.parameterization for s in sources if s.parameterization is not None}
    spans = {
        span
        for source in sources
        if source.parameterization is not None
        and not any(OFFICIAL_TAGS.has(tag.stable_key, Trait.TILEABLE) for tag in source.restrictions)
        for branch in NormalizedExpansion.from_source(source.parameterization).branches
        if (span := OpeningSpan.from_branch(branch)) is not None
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
                build_id=build_id, branch_index=index, opening=branch.opening_formula(), volume=branch.volume_formula()
            )
            for build_id, index in winners
            for branch in (documents[build_id].branches[index],)
        )
        analyses.append(SpanAnalysis(span, result, formulas))
    return tuple(analyses)
