"""Compute and name door records that cover many openings, such as the smallest 3 high door at every width."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.records.application.candidates import CandidateBuild, CandidateTag, door_category
from squid.core.records.application.computation.brackets import CategoryMembers, ScopePool
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.opening_regions import analyze_door_regions, analyze_door_span
from squid.core.records.application.restrictions import observed_limits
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


class SpanAnalyses:
    """Span comparisons, and the records titled from them, kept from one batch to the next.

    Comparing doors over a span is slow, and an edit changes few of the sets of doors compared.
    Only what the latest batch used is kept. Used by one computation at a time.
    """

    def __init__(self) -> None:
        self._facts: dict[object, int] = {}
        self._kept: dict[tuple[int, ...], tuple[SpanAnalysis, ...]] = {}
        self._used: dict[tuple[int, ...], tuple[SpanAnalysis, ...]] = {}
        self._kept_records: dict[object, tuple[ComputedMultiSizeRecord, ...]] = {}
        self._used_records: dict[object, tuple[ComputedMultiSizeRecord, ...]] = {}

    def start_batch(self) -> None:
        """Forget comparisons the previous batch didn't use."""
        self._kept, self._used = self._used, {}
        self._kept_records, self._used_records = self._used_records, {}
        used = {token for key in self._kept for token in key}
        self._facts = {facts: token for facts, token in self._facts.items() if token in used}

    def tokens(self, builds: Iterable[CandidateBuild]) -> dict[int, int]:
        """Number each build by the facts a comparison reads, so that an edited build gets a new number."""
        fresh = max(self._facts.values(), default=-1) + 1
        tokens: dict[int, int] = {}
        for build in builds:
            token = self._facts.setdefault((build.candidate, build.formulas, build.door_opening), fresh)
            tokens[build.candidate.build_id] = token
            fresh += token == fresh
        return tokens

    def compare(self, sources: Sequence[CandidateBuild], tokens: Mapping[int, int]) -> tuple[SpanAnalysis, ...]:
        """Return `analyze_spans(sources)`, from an earlier comparison of the same doors when there is one."""
        key = tuple(tokens[source.candidate.build_id] for source in sources)
        if (found := self._used.get(key)) is None:
            found = self._used[key] = self._kept.get(key) or analyze_spans(sources)
        return found

    def records(
        self, members: CategoryMembers, version_id: int | None, tokens: Mapping[int, int], formatter: TitleFormatter
    ) -> tuple[ComputedMultiSizeRecord, ...]:
        """Return the records of one category, including those without a winner or that could not be proven."""
        types = members.builds[0].types
        # The tags hold the wording that titles use, so a renamed tag gets new titles.
        key = (
            members.identity,
            version_id,
            types,
            members.restrictions,
            tuple(tokens[build.candidate.build_id] for build in members.builds),
        )
        found = self._kept_records.get(key)
        if found is None and (query := DoorRecordQuery.comparing(members.identity, version_id)) is not None:
            found = tuple(
                ComputedMultiSizeRecord.name(analysis, query, version_id, types, members.restrictions, formatter)
                for analysis in self.compare(members.builds, tokens)
            )
        elif found:
            # Keep the comparison as well, or its builds would be numbered again.
            self.compare(members.builds, tokens)
        self._used_records[key] = found or ()
        return found or ()


def compute_multi_size_records(
    pool: ScopePool,
    version_id: int | None,
    analyses: SpanAnalyses,
    *,
    category_limit: int,
    formatter: TitleFormatter,
) -> Iterator[ComputedMultiSizeRecord]:
    """Compare doors over every span in each category an expandable door enters.

    Results that could not be proven are included, so that publication can keep the last ones that were.
    """
    limits = observed_limits(pool.builds)
    tokens = analyses.tokens(pool.builds)
    for bracket in pool.brackets_across_sizes():
        # Every door that describes a span brings its own categories, so the others add none.
        entrants = [build for build in bracket.builds if described_spans(build)]
        for members in bracket.categories(limits, max_size=category_limit, entrants=entrants):
            record_rebuild_checkpoint("comparing doors across sizes")
            yield from analyses.records(members, version_id, tokens, formatter)
