"""Translate stored family facts into exact smallest-record width regions.

Fixing opening height and depth turns each affine inverse parameter mapping into
one polynomial in width, even for XYZ families. We partition wherever opening
consistency, bounds, progressions, or domain predicates can change, then consult
the point evaluator for membership. Unknown membership blocks the whole query;
known exclusions do not. Documents and branches that omit an opening expression
are listed with diagnostics but do not compete, as in point lookup.
Source record claims and sample metrics never compete.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from fractions import Fraction
from itertools import pairwise
from math import lcm
from typing import Literal, Self

from pydantic import AliasChoices, Field, field_validator, model_validator

from squid.core.builds.domain.expansion_evaluation import (
    ExpansionDiagnostic,
    NormalizedBranch,
    NormalizedExpansion,
    PointStatus,
)
from squid.core.builds.domain.expansion_math import (
    Comparison,
    DomainValue,
    ExpressionError,
    Formula,
    Polynomial,
    Predicate,
    scale_formula,
    substitute_formula,
)
from squid.core.records.application.live import DoorRecordCategory, LookupDimension
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.application.models import CandidateBuild
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.models import BuildKind, RecordCriterion, VersionScope
from squid.core.records.domain.opening_regions import Opening
from squid.core.records.domain.region_math import (
    ArithmeticBudget,
    RegionArithmeticError,
    RegionLimitError,
    integer_sign_intervals,
    on_progression,
    polynomial_phases,
)
from squid.core.records.domain.regions import (
    DEFAULT_REGION_LIMITS,
    IntegerProgression,
    RegionAnalysisStatus,
    RegionLimits,
    SmallestRegionAnalysis,
    SmallestRegionCandidate,
    smallest_record_regions,
)

_VARIABLES = ("width",)


@dataclass(frozen=True, slots=True)
class OpeningLine:
    """Integer opening coordinates at index n are intercept + n * direction."""

    intercept: Opening
    direction: Opening

    def opening(self, index: int) -> Opening:
        x, y, z = self.intercept
        a, b, c = self.direction
        return x + index * a, y + index * b, z + index * c

    def index(self, opening: Opening) -> int | None:
        axis = next(i for i, delta in enumerate(self.direction) if delta)
        index, remainder = divmod(opening[axis] - self.intercept[axis], self.direction[axis])
        return index if not remainder and self.opening(index) == opening else None


class DoorRangeQuery(DoorRecordCategory):
    """A smallest-record query varying width at fixed opening height and depth.

    Set version_id to fix the Minecraft version, or follow_current_version to
    resolve the shared pin on each refresh. Leave both unset to include all versions.
    """

    follow_current_version: bool = False
    axis: Literal["width"] = "width"
    criterion: Literal[RecordCriterion.SMALLEST] = Field(
        default=RecordCriterion.SMALLEST, validation_alias=AliasChoices("criterion", "base_title")
    )
    height: LookupDimension
    depth: LookupDimension = 1
    minimum: LookupDimension = 1
    maximum: LookupDimension | None = None

    @field_validator("height", "depth", "minimum", "maximum", mode="before")
    @classmethod
    def validate_dimensions(cls, value: object) -> object:
        if value is not None and type(value) is not int:
            msg = "Opening dimensions and bounds must be integers."
            raise ValueError(msg)
        return value

    def covers(self, category_key: str, version_scope: VersionScope, version_id: int | None) -> bool:
        """Whether this query's widths include a door record category's opening.

        An all-time record matches a query over all versions; an up-to-date record matches one
        that follows the current version or fixes the record's version.
        """
        identity = CategoryIdentity.from_key(category_key)
        if identity is None or identity.kind is not BuildKind.DOOR:
            return False
        width, height, *deeper = (int(part) for part in identity.base_key.split("|")[1].split("x"))
        depth = deeper[0] if deeper else 1
        if version_scope is VersionScope.ALL_TIME:
            versions_match = self.version_id is None and not self.follow_current_version
        else:
            versions_match = self.follow_current_version or (
                self.version_id is not None and self.version_id == version_id
            )
        return (
            versions_match
            and (height, depth) == (self.height, self.depth)
            and self.minimum <= width <= (self.maximum or width)
            and self.identity_for_opening((width, height, depth)).key == category_key
        )

    @model_validator(mode="after")
    def validate_width_bounds(self) -> Self:
        if self.follow_current_version and self.version_id is not None:
            msg = "Choose a fixed version or follow current, not both."
            raise ValueError(msg)
        if self.maximum is not None and self.maximum < self.minimum:
            msg = "The maximum width cannot be smaller than the minimum width."
            raise ValueError(msg)
        return self


@dataclass(frozen=True, slots=True)
class DoorRegionConfiguration:
    """Map local compiler IDs back to stored builds and expansion branches."""

    id: int
    build_id: int
    branch_index: int | None
    diagnostics: tuple[ExpansionDiagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class DoorRangeAnalysis:
    analysis: SmallestRegionAnalysis
    configurations: tuple[DoorRegionConfiguration, ...]


@dataclass(frozen=True, slots=True)
class RangeTag:
    """A tag a range query names; `operator` and `value` are set for a restriction threshold."""

    id: int
    name: str
    slug: str
    operator: str | None = None
    value: str | None = None


@dataclass(frozen=True, slots=True)
class RangeLabels:
    """Names for the tags and version a range query refers to by ID; deleted tags are left out."""

    types: tuple[RangeTag, ...] = ()
    restrictions: tuple[RangeTag, ...] = ()
    version: str | None = None


@dataclass(frozen=True, slots=True)
class DoorRangeResult:
    """A live analysis of approved facts, without a persistent record identity.

    `holders` summarizes every public build that holds a region.
    """

    query: DoorRangeQuery
    evaluated_at: datetime
    analysis: SmallestRegionAnalysis
    configurations: tuple[DoorRegionConfiguration, ...]
    labels: RangeLabels = field(default_factory=RangeLabels, kw_only=True)
    holders: tuple[RecordHolderSummary, ...] = field(default=(), kw_only=True)


def analyze_door_widths(
    sources: Sequence[CandidateBuild],
    *,
    height: int,
    depth: int = 1,
    minimum: int = 1,
    maximum: int | None = None,
    limits: RegionLimits = DEFAULT_REGION_LIMITS,
) -> DoorRangeAnalysis:
    """Analyze candidates already filtered by orientation, tags and version.

    Families may vary along multiple axes; this query varies opening width only.
    Fixed candidates require typed door_opening dimensions. Failure returns no
    partial awards and includes the configuration responsible when identifiable.
    """
    return analyze_door_line(sources, OpeningLine((0, height, depth), (1, 0, 0)), minimum, maximum, limits)


def analyze_door_line(
    sources: Sequence[CandidateBuild],
    line: OpeningLine,
    minimum: int,
    maximum: int | None,
    limits: RegionLimits,
    *,
    budget: ArithmeticBudget | None = None,
) -> DoorRangeAnalysis:
    """Prove all changes in eligibility and rank along one affine opening line."""
    configurations: list[DoorRegionConfiguration] = []
    budget = budget if budget is not None else ArithmeticBudget(limits.arithmetic_steps)
    try:
        query = IntegerProgression(minimum, maximum)
        candidates = _translate_sources(sources, line, query, limits, budget, configurations)
        analysis = smallest_record_regions(
            candidates,
            minimum=minimum,
            maximum=maximum,
            limits=limits,
            budget=budget,
        )
    except (RegionLimitError, ExpressionError) as error:
        analysis = SmallestRegionAnalysis(RegionAnalysisStatus.LIMIT_EXCEEDED, diagnostic=str(error))
    except RegionArithmeticError as error:
        analysis = SmallestRegionAnalysis(RegionAnalysisStatus.UNSUPPORTED, diagnostic=str(error))
    return DoorRangeAnalysis(analysis, tuple(configurations))


def _translate_sources(
    sources: Sequence[CandidateBuild],
    line: OpeningLine,
    query: IntegerProgression,
    limits: RegionLimits,
    budget: ArithmeticBudget,
    configurations: list[DoorRegionConfiguration],
) -> list[SmallestRegionCandidate]:
    candidates: list[SmallestRegionCandidate] = []
    if len(sources) > limits.candidates:
        msg = "Too many source builds for width-region analysis."
        raise RegionLimitError(msg)
    if min(line.opening(query.minimum)) < 1:
        msg = "Opening height and depth must be positive."
        raise RegionArithmeticError(msg)
    for source in sorted(sources, key=lambda item: item.candidate.build_id):
        build = source.candidate
        if source.expansion is None:
            id = len(configurations)
            configurations.append(DoorRegionConfiguration(id, build.build_id, None))
            if source.door_opening is None:
                msg = f"Fixed build {build.build_id} has no verified opening dimensions."
                raise RegionArithmeticError(msg)
            width = line.index(source.door_opening)
            if width is None or not query.contains(width):
                continue
            candidates.append(
                SmallestRegionCandidate(
                    id,
                    build.build_id,
                    (IntegerProgression(width, width),),
                    Polynomial.constant(_VARIABLES, Fraction(build.fixed_volume))
                    if build.fixed_volume is not None
                    else None,
                    build.completion_at,
                    minimum_volume=build.minimum_volume,
                )
            )
            continue
        expansion = NormalizedExpansion.from_source(source.expansion)
        if not expansion.branches:
            configurations.append(
                DoorRegionConfiguration(len(configurations), build.build_id, None, expansion.diagnostics)
            )
            continue
        for branch in expansion.branches:
            id = len(configurations)
            configurations.append(DoorRegionConfiguration(id, build.build_id, branch.index, branch.diagnostics))
            if len(configurations) > limits.candidates:
                msg = "Too many source configurations for width-region analysis."
                raise RegionLimitError(msg)
            if branch.inverse is None:
                if branch.opening_stated:
                    msg = f"Build {build.build_id}, branch {branch.index}: opening coordinates do not determine parameters."
                    raise RegionArithmeticError(msg)
                continue
            candidate, issues = _branch_candidate(
                expansion, branch, branch.inverse, id, build.build_id, line, query, limits, budget
            )
            candidates.append(candidate)
            if issues:
                configurations[id] = replace(configurations[id], diagnostics=(*branch.diagnostics, *issues))
    return candidates


def _branch_candidate(
    expansion: NormalizedExpansion,
    branch: NormalizedBranch,
    inverse: tuple[tuple[Fraction, ...], ...],
    id: int,
    build_id: int,
    line: OpeningLine,
    query: IntegerProgression,
    limits: RegionLimits,
    budget: ArithmeticBudget,
) -> tuple[SmallestRegionCandidate, tuple[ExpansionDiagnostic, ...]]:
    coordinates = tuple(
        Polynomial.create(_VARIABLES, {(1,): Fraction(delta), (0,): Fraction(offset)})
        for delta, offset in zip(line.direction, line.intercept, strict=True)
    )
    parameters = tuple(
        Polynomial.create(
            _VARIABLES,
            {
                (1,): sum((c * d for c, d in zip(row[:3], line.direction, strict=True)), Fraction(0)),
                (0,): sum((c * o for c, o in zip(row[:3], line.intercept, strict=True)), row[3]),
            },
        )
        for row in inverse
    )

    def substitute(formula: Formula) -> Formula:
        return substitute_formula(formula, parameters, variables=_VARIABLES)

    # A zero comparison captures every place an opening equation can change truth.
    comparisons = [
        (DomainValue(substitute(formula)), DomainValue(expected))
        for formula, expected in zip(branch.opening, coordinates, strict=True)
    ]
    periodic: list[Formula] = list(parameters)
    for parameter, coordinate in zip(expansion.source.parameters, parameters, strict=True):
        thresholds = [value for value in (parameter.minimum, parameter.maximum) if value is not None]
        start = parameter.minimum
        if start is not None and parameter.initial_steps is not None:
            for step in parameter.initial_steps:
                start += step
                thresholds.append(start)
            if parameter.repeating_steps is not None:
                # On each residue, the parameter changes by multiples of the
                # repeating cycle, so membership cannot change between bounds.
                periodic.append(scale_formula(coordinate, Fraction(1, sum(parameter.repeating_steps))))
        comparisons.extend((DomainValue(coordinate), DomainValue(_constant(value))) for value in thresholds)
    if branch.domain is not None:
        comparisons.extend(
            (
                DomainValue(substitute(comparison.left.expression), comparison.left.modulus),
                DomainValue(substitute(comparison.right.expression), comparison.right.modulus),
            )
            for comparison in _comparisons(branch.domain)
        )
    # Split at every change in axis positivity or agreement between sources.
    # The point evaluator can then decide volume eligibility once per span.
    for check, _ in branch.volume_checks:
        comparisons.append(
            (DomainValue(substitute(check.left.expression)), DomainValue(substitute(check.right.expression)))
        )
    for left, right in comparisons:
        # Plain rational comparisons need sign boundaries, not integral values.
        # Residue refinement is needed only for rounding and modulo here.
        periodic.extend(
            scale_formula(value.expression, Fraction(1, value.modulus or 1))
            for value in (left, right)
            if value.modulus is not None or not isinstance(value.expression, Polynomial)
        )
    period = 1
    for formula in periodic:
        budget.spend()
        period = lcm(period, polynomial_phases(formula, max_period=limits.period).period)
        if period > limits.period:
            msg = f"Build {build_id}, branch {branch.index}: domain needs too many residue classes."
            raise RegionLimitError(msg)
    domains: list[IntegerProgression] = []
    issues: dict[ExpansionDiagnostic, int] = {}
    volume = substitute(branch.volume) if branch.volume is not None else None
    # Evaluate only this branch; other alternatives are translated independently.
    single = replace(expansion, branches=(branch,))
    for residue in range(period):
        low = -(-(query.minimum - residue) // period)
        high = None if query.maximum is None else (query.maximum - residue) // period
        if high is not None and high < low:
            continue
        boundaries = {low}
        if high is not None:
            boundaries.add(high + 1)
        for left, right in comparisons:
            budget.spend()
            a = _domain_polynomial(left, period, residue)
            b = _domain_polynomial(right, period, residue)
            # A nonintegral modulo operand fails throughout this residue class.
            # The point evaluator decides whether boolean short-circuiting reaches it.
            if a is None or b is None:
                continue
            difference = a.add(b.scale(Fraction(-1)))
            for interval in integer_sign_intervals(difference, minimum=low, maximum=high, budget=budget):
                boundaries.add(interval.minimum)
                if interval.maximum is not None:
                    boundaries.add(interval.maximum + 1)
        ordered = sorted(boundaries)
        spans = [*pairwise(ordered), (ordered[-1], None)] if high is None else list(pairwise(ordered))
        for start, stop in spans:
            budget.spend()
            width = period * start + residue
            point = single.evaluate(line.opening(width)).configurations[0]
            if point.status is PointStatus.UNRESOLVED:
                msg = f"Build {build_id}, branch {branch.index}: membership is unknown at width {width}."
                raise RegionArithmeticError(msg)
            if point.status is PointStatus.SUPPORTED:
                if branch.volume_checks:
                    failed = [issue for _, issue in branch.volume_checks if issue in point.diagnostics]
                    if failed:
                        for issue in failed:
                            issues.setdefault(issue, width)
                        continue
                if volume is not None:
                    value = volume.evaluate((width,))
                    measured = value.numerator if value > 0 and value.denominator == 1 else None
                    if measured != point.volume:
                        msg = f"Build {build_id}, branch {branch.index}: translated volume disagrees with point evaluation."
                        raise RegionArithmeticError(msg)
                domain = IntegerProgression(
                    width, None if stop is None else period * (stop - 1) + residue, period, residue
                )
                if domains and domains[-1].residue == residue and domains[-1].maximum == width - period:
                    previous = domains.pop()
                    domain = replace(domain, minimum=previous.minimum)
                domains.append(domain)
                if len(domains) > limits.domain_pieces:
                    msg = f"Build {build_id}, branch {branch.index}: too many domain pieces."
                    raise RegionLimitError(msg)
    dated_widths = tuple(
        (index, item.completed_at)
        for item in branch.source.completions
        if (index := line.index(item.opening)) is not None
    )
    return SmallestRegionCandidate(id, build_id, tuple(domains), volume, dated_widths=dated_widths), tuple(
        replace(issue, message=f"{issue.message} Witness width: {width}.") for issue, width in issues.items()
    )


def _constant(value: int) -> Polynomial:
    return Polynomial.constant(_VARIABLES, Fraction(value))


def _comparisons(predicate: Predicate) -> tuple[Comparison, ...]:
    if isinstance(predicate, Comparison):
        return (predicate,)
    return tuple(comparison for child in predicate.children for comparison in _comparisons(child))


def _domain_polynomial(value: DomainValue, period: int, residue: int) -> Polynomial | None:
    polynomial = on_progression(value.expression, period, residue)
    if value.modulus is None:
        return polynomial
    constant = polynomial.evaluate((0,))
    if constant.denominator != 1:
        return None
    return _constant(constant.numerator % value.modulus)
