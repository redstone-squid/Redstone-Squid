"""Prove smallest-door records over integer openings.

Finite parameter domains can be checked exhaustively with the point resolver.
An affine line uses the polynomial crossing solver, including unbounded rays.
For several independent steps, compare volumes symbolically over their shared
grid. Every fixed opening and dated configuration is checked separately.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from fractions import Fraction
from itertools import accumulate, combinations, pairwise, product
from math import gcd, lcm, prod
from typing import Literal

from squid.core.builds.domain.expansion import ExpansionBranch, ExpansionParameter
from squid.core.builds.domain.expansion_evaluation import NormalizedBranch, NormalizedExpansion, PointStatus
from squid.core.builds.domain.expansion_math import (
    Comparison,
    DomainValue,
    ExpressionError,
    Formula,
    Polynomial,
    Predicate,
    RoundedFormula,
    substitute_formula,
)
from squid.core.builds.domain.openings import Opening, OpeningCondition, OpeningGrid, OpeningStep
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.lines import analyze_door_line
from squid.core.records.application.doors.live import DoorRecordLookup, evaluate_door_record
from squid.core.records.domain.models import RecordResolution
from squid.core.records.domain.regions.math import (
    ArithmeticBudget,
    RegionArithmeticError,
    RegionLimitError,
    integer_sign_intervals,
)
from squid.core.records.domain.regions.openings import DoorRegionResult, DoorWinningRegion, OpeningLine
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.records.domain.regions.widths import (
    DEFAULT_REGION_LIMITS,
    IntegerProgression,
    RegionAnalysisStatus,
    RegionLimits,
    merge_progressions,
)


@dataclass(frozen=True, slots=True)
class _Branch:
    source: CandidateBuild
    branch: NormalizedBranch


def analyze_door_regions(
    sources: Sequence[CandidateBuild], *, limits: RegionLimits = DEFAULT_REGION_LIMITS
) -> DoorRegionResult:
    """Analyze sources already filtered to one query's edition, version and tags.

    Openings that a door's source leaves unresolved are ignored, and the door is named in the
    result. A door that supports openings this analysis can't compare still fails it, since
    ignoring those could name the wrong winner.
    """
    settled, unsettled = _settle(sources)
    return _checked(lambda: _analyze(settled, limits), unsettled)


def analyze_door_span(
    sources: Sequence[CandidateBuild], span: OpeningSpan, *, limits: RegionLimits = DEFAULT_REGION_LIMITS
) -> DoorRegionResult:
    """Compare doors as `analyze_door_regions` does, but only at the openings of a one-dimensional span.

    This can succeed where comparing every opening is unsupported, since other openings don't
    matter. Only doors that might reach the span count as unsettled.
    """
    line = span.line
    assert line is not None, "A span of any width and height has no line."
    settled, unsettled = _settle(sources, span)
    return _checked(lambda: _analyze_line(settled, line, limits), unsettled)


def _checked(analyze: Callable[[], tuple[DoorWinningRegion, ...]], unsettled: tuple[int, ...]) -> DoorRegionResult:
    try:
        regions = analyze()
    except (RegionLimitError, ExpressionError) as error:
        return DoorRegionResult(status=RegionAnalysisStatus.LIMIT_EXCEEDED, diagnostic=str(error))
    except RegionArithmeticError as error:
        return DoorRegionResult(status=RegionAnalysisStatus.UNSUPPORTED, diagnostic=str(error))
    return DoorRegionResult(status=RegionAnalysisStatus.EXACT, regions=regions, unsettled_build_ids=unsettled)


def _settle(
    sources: Sequence[CandidateBuild], span: OpeningSpan | None = None
) -> tuple[list[CandidateBuild], tuple[int, ...]]:
    """Limit each door to the openings its source settles, and name the doors this changes.

    With `span`, leave out the names of doors whose formulas all describe spans apart from it.
    """
    settled: list[CandidateBuild] = []
    unsettled: list[int] = []
    for source in sources:
        if (document := source.parameterization) is not None:
            expansion = NormalizedExpansion.from_source(document)
            known = expansion.settled()
            if known != document:
                source = replace(source, parameterization=known)
                reached = [OpeningSpan.from_branch(branch) for branch in expansion.branches if branch.opening_stated]
                if span is None or any(other is None or other.meets(span) for other in reached):
                    unsettled.append(source.candidate.build_id)
        settled.append(source)
    return settled, tuple(sorted(unsettled))


def _analyze_line(
    sources: Sequence[CandidateBuild], line: OpeningLine, limits: RegionLimits
) -> tuple[DoorWinningRegion, ...]:
    budget = ArithmeticBudget(limits.arithmetic_steps)
    families = [source for source in sources if source.parameterization is not None]
    fixed: dict[Opening, list[CandidateBuild]] = defaultdict(list)
    for source in sources:
        opening = source.door_opening
        if source.parameterization is None and opening is not None and (line.index(opening) or 0) >= 1:
            fixed[opening].append(source)
    regions = _line_regions(families, line, limits, budget)
    budget.spend(len(fixed) * (len(families) + 1) + sum(map(len, fixed.values())))
    return _with_exact_openings(regions, set(fixed), families, fixed, limits, budget)


def _analyze(sources: Sequence[CandidateBuild], limits: RegionLimits) -> tuple[DoorWinningRegion, ...]:
    fixed: dict[Opening, list[CandidateBuild]] = defaultdict(list)
    families: list[CandidateBuild] = []
    points: set[Opening] = set()
    lines: set[OpeningLine] = set()
    charts: dict[OpeningGrid, list[_Branch]] = defaultdict(list)
    symbolic: dict[int, CandidateBuild] = {}
    budget = ArithmeticBudget(limits.arithmetic_steps)
    family_configurations = 0
    for source in sorted(sources, key=lambda s: s.candidate.build_id):
        if source.parameterization is None:
            if source.door_opening is None:
                msg = f"Fixed build {source.candidate.build_id} has no verified opening."
                raise RegionArithmeticError(msg)
            fixed[source.door_opening].append(source)
            points.add(source.door_opening)
            continue
        family = NormalizedExpansion.from_source(source.parameterization)
        families.append(source)
        family_configurations += max(1, len(family.branches))
        parameters = family.source.parameters
        bounds = tuple((p.minimum or 0, p.maximum) for p in parameters)
        size = prod(high - low + 1 for low, high in bounds if high is not None)
        finite = all(high is not None for _, high in bounds) and size <= limits.regions
        for branch in family.branches:
            if not branch.opening_stated:
                continue
            if branch.inverse is None:
                msg = f"Build {source.candidate.build_id}, branch {branch.index}: unsupported opening mapping."
                raise RegionArithmeticError(msg)
            if any(p.minimum is None for p in parameters):
                msg = f"Build {source.candidate.build_id} has a parameter with no established lower bound."
                raise RegionArithmeticError(msg)
            points.update(completion.opening for completion in branch.source.completions)
            if finite:
                budget.spend(size)
                for values in product(*(range(low, high + 1) for low, high in bounds if high is not None)):
                    width, height, depth = (formula.evaluate(values) for formula in branch.opening)
                    if all(axis >= 1 and axis.denominator == 1 for axis in (width, height, depth)):
                        points.add((width.numerator, height.numerator, depth.numerator))
            else:
                symbolic[source.candidate.build_id] = source
                if len(parameters) == 1:
                    lines.add(_opening_line(branch))
                else:
                    for grid in _branch_grids(parameters, branch, limits):
                        charts[grid].append(_Branch(source, branch))
    if len(symbolic) > limits.candidates or len(charts) + len(lines) > limits.domain_pieces:
        msg = "Symbolic opening domains exceed the region analysis limits."
        raise RegionLimitError(msg)

    regions: list[DoorWinningRegion] = []
    # All other constructions with bounded domains and all fixed doors are
    # compared at their exact openings below.
    for line in sorted(lines, key=lambda line: (line.intercept, line.direction)):
        regions.extend(_line_regions(tuple(symbolic.values()), line, limits, budget))
        if len(regions) > limits.regions:
            msg = "The result exceeds the region count limit."
            raise RegionLimitError(msg)
    for left, right in combinations(lines, 2):
        if (intersection := _intersection(left, right)) is not None:
            points.add(intersection)
    line_domains = tuple(
        line.grid(1, None) for line in sorted(lines, key=lambda item: (item.intercept, item.direction))
    )
    budget.spend(len(points) * (family_configurations + 1) + sum(map(len, fixed.values())))
    for parent_grid, participants in _partition_grids(charts, limits):
        # Exact exceptions are ranked later with every entrant. Split here so
        # polynomial sign regions are proved over their actual publication area.
        cells = [parent_grid]
        budget.spend(len(points))
        for opening in sorted(points):
            if parent_grid.contains(opening):
                budget.spend(len(cells))
                cells = [part for cell in cells for part in cell.without(opening)]
                if len(cells) > limits.regions:
                    msg = "Exceptional openings exceed the grid count limit."
                    raise RegionLimitError(msg)
        for region in (r for cell in cells for r in _rank_grid(cell, participants, budget)):
            # The line solver already ranked every construction on these lines.
            # A line can cut diagonally through an unbounded plane or box.
            holes = tuple(line for line in line_domains if not _disjoint(region.domain, line))
            if any(_on_line(region.domain, line) for line in holes):
                continue
            if holes:
                region = region.model_copy(update={"excluded_lines": holes})
                if not any(region.contains(opening) for _, opening in _samples(region.domain, budget)):
                    msg = "Could not establish a winning opening outside the intersecting lines."
                    raise RegionArithmeticError(msg)
            regions.append(region)
            if len(regions) > limits.regions:
                msg = "The result exceeds the region count limit."
                raise RegionLimitError(msg)

    return _with_exact_openings(regions, points, families, fixed, limits, budget)


def _line_regions(
    sources: Sequence[CandidateBuild], line: OpeningLine, limits: RegionLimits, budget: ArithmeticBudget
) -> list[DoorWinningRegion]:
    """The winning openings of `sources` along `line`, from its first positive opening."""
    result = analyze_door_line(sources, line, 1, None, limits, budget=budget)
    if result.analysis.status is not RegionAnalysisStatus.EXACT:
        message = result.analysis.diagnostic or "The line comparison failed."
        limited = result.analysis.status is RegionAnalysisStatus.LIMIT_EXCEEDED
        raise RegionLimitError(message) if limited else RegionArithmeticError(message)
    awards: dict[tuple[RecordResolution, tuple[tuple[int, int | None], ...]], list[IntegerProgression]] = defaultdict(
        list
    )
    for piece in result.analysis.regions:
        if piece.resolution:
            winners = (result.configurations[index] for index in piece.holder_configuration_ids)
            awards[piece.resolution, tuple((w.build_id, w.branch_index) for w in winners)].append(piece.domain)
    return [
        DoorWinningRegion(
            domain=line.grid(domain.minimum, domain.maximum, domain.period),
            resolution=resolution,
            configurations=configurations,
        )
        for (resolution, configurations), domains in awards.items()
        for domain in merge_progressions(domains)
    ]


def _with_exact_openings(
    regions: list[DoorWinningRegion],
    openings: Set[Opening],
    families: Sequence[CandidateBuild],
    fixed: Mapping[Opening, Sequence[CandidateBuild]],
    limits: RegionLimits,
    budget: ArithmeticBudget,
) -> tuple[DoorWinningRegion, ...]:
    """Rank every door again at each of `openings` and cut out the ones with another winner."""
    exact: list[DoorWinningRegion] = []
    for opening in sorted(openings):
        winner = _at(opening, (*families, *fixed.get(opening, ())))
        budget.spend(len(regions))
        containing = [region for region in regions if region.contains(opening)]
        if winner and len(containing) == 1 and _same_award(winner, containing[0]):
            continue
        for region in containing:
            regions.remove(region)
            regions.extend(region.model_copy(update={"domain": grid}) for grid in region.domain.without(opening))
        if winner is not None:
            exact.append(winner)
        if len(regions) > limits.regions:
            msg = "Splitting at exceptional openings exceeds the region count limit."
            raise RegionLimitError(msg)
    regions.extend(_coalesce(exact))
    if len(regions) > limits.regions:
        msg = "The result exceeds the region count limit."
        raise RegionLimitError(msg)
    regions.sort(key=lambda r: (r.domain.origin, r.holder_ids))
    return tuple(regions)


def _at(opening: Opening, sources: Sequence[CandidateBuild]) -> DoorWinningRegion | None:
    if max(opening) > 2**31 - 1 or min(opening) < 1:
        msg = "An opening exceeds the exact lookup coordinate limits."
        raise RegionLimitError(msg)
    result = evaluate_door_record(
        DoorRecordLookup(opening=opening), sources, evaluated_at=datetime.min.replace(tzinfo=UTC)
    )
    for config in result.configurations:
        if config.membership is PointStatus.UNRESOLVED:
            msg = f"Build {config.build_id} has unresolved membership at {opening}."
            raise RegionArithmeticError(msg)
    if not result.resolution:
        return None
    configs = tuple(result.configurations[i] for i in result.holder_configuration_ids)
    return DoorWinningRegion(
        domain=OpeningGrid(origin=opening),
        resolution=result.resolution,
        configurations=tuple((c.build_id, c.branch_index) for c in configs),
    )


def _same_award(a: DoorWinningRegion, b: DoorWinningRegion) -> bool:
    return a.resolution == b.resolution and a.configurations == b.configurations


def _coalesce(points: list[DoorWinningRegion]) -> Iterator[DoorWinningRegion]:
    """Merge exact points into lines, then parallel lines into planes and boxes."""
    pieces = points
    for _ in range(3):
        groups: dict[tuple[object, ...], list[DoorWinningRegion]] = defaultdict(list)
        for piece in pieces:
            groups[piece.resolution, piece.configurations, piece.domain.steps].append(piece)
        merged: list[DoorWinningRegion] = []
        for group in groups.values():
            group.sort(key=lambda r: r.domain.origin)
            i = 0
            while i < len(group):
                first = group[i]
                i += 1
                if i == len(group):
                    merged.append(first)
                    break
                origin = first.domain.origin
                x, y, z = group[i].domain.origin
                delta = (x - origin[0], y - origin[1], z - origin[2])
                if any(a and b for step in first.domain.steps for a, b in zip(step.delta, delta, strict=True)):
                    merged.append(first)
                    continue
                count = 1
                while i < len(group) and group[i].domain.origin == tuple(
                    o + count * d for o, d in zip(origin, delta, strict=True)
                ):
                    i += 1
                    count += 1
                domain = OpeningGrid(
                    origin=origin, steps=(*first.domain.steps, OpeningStep(delta=delta, last=count - 1))
                )
                merged.append(first.model_copy(update={"domain": domain}))
        if len(merged) == len(pieces):
            break
        pieces = merged
    yield from pieces


def _opening_line(branch: NormalizedBranch) -> OpeningLine:
    """A canonical primitive ray containing every integer opening of this affine branch."""
    offsets: list[int] = []
    strides: list[int] = []
    for axis in branch.opening:
        if not isinstance(axis, Polynomial) or axis.degree > 1 or any(v.denominator != 1 for _, v in axis.terms):
            msg = "Unbounded opening lines require integral affine opening expressions."
            raise RegionArithmeticError(msg)
        terms = dict(axis.terms)
        offsets.append(int(terms.get((0,), 0)))
        strides.append(int(terms.get((1,), 0)))
    divisor = gcd(*strides)
    if not divisor or min(strides) < 0 or any(not d and o < 1 for d, o in zip(strides, offsets, strict=True)):
        msg = "Unbounded opening lines must advance through positive openings."
        raise RegionArithmeticError(msg)
    a, b, c = (d // divisor for d in strides)
    direction = a, b, c
    # Set index one to the first positive integer opening on the primitive ray.
    shift = max(-((o - 1) // d) for o, d in zip(offsets, direction, strict=True) if d) - 1
    return OpeningLine((offsets[0] + a * shift, offsets[1] + b * shift, offsets[2] + c * shift), direction)


def _intersection(left: OpeningLine, right: OpeningLine) -> Opening | None:
    offset = [b - a for a, b in zip(left.intercept, right.intercept, strict=True)]
    for i, j in combinations(range(3), 2):
        a, b = left.direction[i], left.direction[j]
        c, d = right.direction[i], right.direction[j]
        determinant = a * d - b * c
        if determinant:
            value, remainder = divmod(offset[i] * d - offset[j] * c, determinant)
            point = left.opening(value)
            index = right.index(point)
            return point if not remainder and value >= 1 and index is not None and index >= 1 else None
    return None


def _parameter_spans(parameter: ExpansionParameter) -> Iterator[tuple[int, int, int | None]]:
    start, maximum = parameter.minimum, parameter.maximum
    if start is None or parameter.maximum_kind == "unknown":
        msg = f"Parameter {parameter.name} has an unknown bound."
        raise RegionArithmeticError(msg)
    if maximum == start:
        yield start, 1, 0
        return
    if parameter.initial_steps is None or parameter.repeating_steps is None:
        msg = f"Parameter {parameter.name} has an unknown layer progression."
        raise RegionArithmeticError(msg)
    for step in parameter.initial_steps:
        if maximum is not None and start > maximum:
            return
        yield start, 1, 0
        start += step
    period = sum(parameter.repeating_steps)
    for offset in (0, *accumulate(parameter.repeating_steps[:-1])):
        first = start + offset
        if maximum is None or first <= maximum:
            yield first, period, None if maximum is None else (maximum - first) // period


def _branch_grids(
    parameters: tuple[ExpansionParameter, ...], branch: NormalizedBranch, limits: RegionLimits
) -> Iterator[OpeningGrid]:
    axes: list[Polynomial] = []
    for axis in branch.opening:
        if not isinstance(axis, Polynomial) or axis.degree > 1:
            msg = "A symbolic opening grid requires affine opening expressions."
            raise RegionArithmeticError(msg)
        axes.append(axis)
    spans = [tuple(_parameter_spans(parameter)) for parameter in parameters]
    if prod(map(len, spans)) > limits.domain_pieces:
        msg = "A parameter domain exceeds the grid count limit."
        raise RegionLimitError(msg)
    for domain in product(*spans):
        initial = tuple(low for low, _, _ in domain)
        base = tuple(axis.evaluate(initial) for axis in axes)
        if any(value.denominator != 1 or value < 1 for value in base):
            msg = "A symbolic opening grid must start at a positive integer opening."
            raise RegionArithmeticError(msg)
        w, h, d = (int(value) for value in base)
        steps: list[OpeningStep] = []
        for i, (_, increment, last) in enumerate(domain):
            if last == 0:
                continue
            next_values = (*initial[:i], initial[i] + increment, *initial[i + 1 :])
            displacement = tuple(axis.evaluate(next_values) - v for axis, v in zip(axes, base, strict=True))
            if any(v.denominator != 1 or v < 0 for v in displacement):
                msg = "Symbolic opening grid steps must be nonnegative integers."
                raise RegionArithmeticError(msg)
            a, b, c = map(int, displacement)
            delta = (a, b, c)
            if not any(delta) or any(x and y for step in steps for x, y in zip(step.delta, delta, strict=True)):
                msg = "Two independent parameters vary the same opening coordinate."
                raise RegionArithmeticError(msg)
            steps.append(OpeningStep(delta=delta, last=last))
        steps.sort(key=lambda step: next(i for i, d in enumerate(step.delta) if d))
        yield OpeningGrid(origin=(w, h, d), steps=tuple(steps))


def _disjoint(a: OpeningGrid, b: OpeningGrid) -> bool:
    for i in range(3):
        low, high = sorted((a, b), key=lambda g: g.origin[i])
        lstep = next((s for s in low.steps if s.delta[i]), None)
        hstep = next((s for s in high.steps if s.delta[i]), None)
        difference = high.origin[i] - low.origin[i]
        if difference and (lstep is None or (lstep.last is not None and lstep.delta[i] * lstep.last < difference)):
            return True
        divisor = gcd(lstep.delta[i] if lstep else 0, hstep.delta[i] if hstep else 0)
        if divisor and difference % divisor:
            return True
    return False


def _polynomial(formula: Formula) -> Polynomial:
    if isinstance(formula, Polynomial):
        return formula
    if isinstance(formula, RoundedFormula):
        poly = _polynomial(formula.operand)
        if poly.degree == 0:
            return Polynomial.constant(poly.variables, formula.evaluate((0,) * len(poly.variables)))
        if any(c.denominator != 1 for _, c in poly.terms):
            msg = "Nonintegral rounding needs a finer multidimensional grid."
            raise RegionArithmeticError(msg)
        return poly
    left, right = _polynomial(formula.left), _polynomial(formula.right)
    return left.add(right) if formula.operator == "add" else left.multiply(right)


def _bounds(poly: Polynomial, grid: OpeningGrid) -> tuple[Fraction | None, Fraction | None]:
    """Enclose all values using nonnegative integer step indices."""
    lower: Fraction | None = Fraction(0)
    upper: Fraction | None = Fraction(0)
    for powers, coeff in poly.terms:
        if not any(powers):
            if lower is not None:
                lower += coeff
            if upper is not None:
                upper += coeff
            continue
        finite = all(not p or step.last is not None for p, step in zip(powers, grid.steps, strict=True))
        maximum = prod((step.last or 0) ** p for p, step in zip(powers, grid.steps, strict=True)) if finite else None
        if coeff < 0:
            lower = lower + coeff * maximum if lower is not None and maximum is not None else None
        else:
            upper = upper + coeff * maximum if upper is not None and maximum is not None else None
    return lower, upper


def _sign(poly: Polynomial, grid: OpeningGrid) -> int | None:
    lower, upper = _bounds(poly, grid)
    if lower is not None and lower > 0:
        return 1
    if upper is not None and upper < 0:
        return -1
    if lower == upper == 0:
        return 0
    return None


def _partition_grids(
    charts: dict[OpeningGrid, list[_Branch]], limits: RegionLimits
) -> Iterator[tuple[OpeningGrid, list[_Branch]]]:
    """Partition aligned grids at every start and end in parameter coordinates."""
    pending = dict(charts)
    while pending:
        anchor = next(iter(pending))
        directions = tuple(step.delta for step in anchor.steps)
        aligned: list[tuple[tuple[int, ...], OpeningGrid, list[_Branch]]] = []
        for grid in tuple(pending):
            if tuple(step.delta for step in grid.steps) == directions:
                origin = anchor.indices(grid.origin, bounded=False)
                if origin is not None:
                    aligned.append((origin, grid, pending.pop(grid)))
        if any(not _disjoint(grid, other) for _, grid, _ in aligned for other in pending):
            msg = "Overlapping opening grids have incompatible steps or axes."
            raise RegionArithmeticError(msg)
        intervals: list[list[tuple[int, int | None]]] = []
        for i in range(len(directions)):
            cuts: set[int] = set()
            unbounded = False
            for offset, grid, _ in aligned:
                cuts.add(offset[i])
                last = grid.steps[i].last
                if last is None:
                    unbounded = True
                else:
                    cuts.add(offset[i] + last + 1)
            ordered = sorted(cuts)
            axis: list[tuple[int, int | None]] = [(a, b - 1) for a, b in pairwise(ordered)]
            if unbounded:
                axis.append((ordered[-1], None))
            intervals.append(axis)
        if prod(map(len, intervals)) > limits.regions:
            msg = "Opening boundaries exceed the region count limit."
            raise RegionLimitError(msg)
        for cell in product(*intervals):
            corner = [
                base + sum(lo * delta[i] for (lo, _), delta in zip(cell, directions, strict=True))
                for i, base in enumerate(anchor.origin)
            ]
            x, y, z = corner
            participants = [branch for _, grid, branches in aligned if grid.contains((x, y, z)) for branch in branches]
            if participants:
                steps = tuple(
                    OpeningStep(delta=delta, last=None if hi is None else hi - lo)
                    for (lo, hi), delta in zip(cell, directions, strict=True)
                    if hi != lo
                )
                yield OpeningGrid(origin=(x, y, z), steps=steps), participants


def _rank_grid(
    grid: OpeningGrid, participants: Sequence[_Branch], budget: ArithmeticBudget
) -> Iterator[DoorWinningRegion]:
    budget.spend()
    surfaces: list[Polynomial] = []
    for boundary in _boundaries(grid, participants):
        budget.spend()
        if _sign(boundary, grid) is not None or boundary in surfaces:
            continue
        axes = {i for powers, _ in boundary.terms for i, power in enumerate(powers) if power}
        if len(axes) == 1:
            axis = axes.pop()
            polynomial = Polynomial.create(("n",), {(powers[axis],): coeff for powers, coeff in boundary.terms})
            spans = integer_sign_intervals(polynomial, minimum=0, maximum=grid.steps[axis].last, budget=budget)
            if len(spans) > 1:
                for span in spans:
                    yield from _rank_grid(grid.slice(axis, span.minimum, span.maximum), participants, budget)
                return
        else:
            surfaces.append(boundary)
    if not surfaces:
        winner = _grid_result(grid.origin, grid, participants)
        if winner:
            yield winner
        return
    # On a fixed sign cell every eligibility and ordering comparison has the
    # same answer. Witnesses establish nonemptiness; sampling alone is never
    # used to infer that a holder wins elsewhere.
    for signature, opening in _witnesses(grid, surfaces, budget).items():
        winner = _grid_result(opening, grid, participants)
        if winner:
            conditions = tuple(_condition(grid, p, s) for p, s in zip(surfaces, signature, strict=True))
            yield winner.model_copy(update={"conditions": conditions})


def _witnesses(
    grid: OpeningGrid, surfaces: Sequence[Polynomial], budget: ArithmeticBudget
) -> dict[tuple[int, ...], Opening]:
    count = 1
    for poly in surfaces:
        divisor = lcm(*(c.denominator for _, c in poly.terms))
        multiple = gcd(*(int(c * divisor) for powers, c in poly.terms if any(powers)))
        constant = int(poly.evaluate((0,) * len(grid.steps)) * divisor)
        # A nonzero residue of the constant makes an integer zero impossible.
        lower, upper = _bounds(poly, grid)
        count *= (
            int(lower is None or lower < 0)
            + int(upper is None or upper > 0)
            + int(not (multiple and constant % multiple))
        )
        if count > budget.remaining:
            msg = "Too many polynomial sign cells for region analysis."
            raise RegionLimitError(msg)
    witnesses: dict[tuple[int, ...], Opening] = {}
    for indices, _ in _samples(grid, budget):
        samples = {indices}
        # Search along each coordinate for exact equalities or narrow winning
        # bands. This finds e.g. z = x*y even far between sampled depths.
        for axis, step in enumerate(grid.steps):
            for surface in surfaces:
                terms: dict[tuple[int, ...], Fraction] = defaultdict(Fraction)
                for powers, coefficient in surface.terms:
                    terms[(powers[axis],)] += coefficient * prod(
                        value**power for i, (value, power) in enumerate(zip(indices, powers, strict=True)) if i != axis
                    )
                line = Polynomial.create(("n",), terms)
                if line.degree > 0:
                    for span in integer_sign_intervals(line, minimum=0, maximum=step.last, budget=budget):
                        samples.add((*indices[:axis], span.minimum, *indices[axis + 1 :]))
        for sample in sorted(samples):
            values = (poly.evaluate(sample) for poly in surfaces)
            signature = tuple((v > 0) - (v < 0) for v in values)
            witnesses.setdefault(signature, _opening(grid, sample))
            if len(witnesses) == count:
                return witnesses
    msg = "Could not establish all polynomial sign cells in this opening grid."
    raise RegionArithmeticError(msg)


def _on_line(grid: OpeningGrid, line: OpeningGrid) -> bool:
    if not line.contains(grid.origin):
        return False
    for step in grid.steps:
        x, y, z = (a + b for a, b in zip(grid.origin, step.delta, strict=True))
        if not line.contains((x, y, z)):
            return False
    return True


def _samples(grid: OpeningGrid, budget: ArithmeticBudget) -> Iterator[tuple[tuple[int, ...], Opening]]:
    axes = [
        tuple(
            sorted(
                {
                    v
                    for v in (0, 1, 2, 3, 4, 8, 16, 32, 64, 256, 4096, step.last)
                    if v is not None and (step.last is None or v <= step.last)
                }
            )
        )
        for step in grid.steps
    ]
    for indices in product(*axes):
        budget.spend()
        yield indices, _opening(grid, indices)


def _opening(grid: OpeningGrid, indices: tuple[int, ...]) -> Opening:
    x, y, z = (
        base + sum(n * step.delta[i] for n, step in zip(indices, grid.steps, strict=True))
        for i, base in enumerate(grid.origin)
    )
    return x, y, z


def _condition(grid: OpeningGrid, poly: Polynomial, sign: int) -> OpeningCondition:
    # Store predicates in opening coordinates so that slicing a grid cannot
    # accidentally change the origin of a published polynomial.
    variables = ("width", "height", "depth")
    indices = []
    for step in grid.steps:
        axis = next(i for i, delta in enumerate(step.delta) if delta)
        indices.append(
            Polynomial.create(
                variables,
                {
                    (0, 0, 0): Fraction(-grid.origin[axis], step.delta[axis]),
                    tuple(int(i == axis) for i in range(3)): Fraction(1, step.delta[axis]),
                },
            )
        )
    world = _polynomial(substitute_formula(poly, tuple(indices), variables=variables))
    scale = lcm(*(c.denominator for _, c in world.terms))
    terms = tuple(((powers[0], powers[1], powers[2]), int(c * scale)) for powers, c in world.terms)
    direction: Literal[-1, 0, 1] = -1 if sign < 0 else 1 if sign > 0 else 0
    return OpeningCondition(terms=terms, sign=direction)


def _boundaries(grid: OpeningGrid, participants: Sequence[_Branch]) -> Iterator[Polynomial]:
    """Polynomials whose signs decide membership, volume eligibility and rank."""
    variables = ("i", "j", "k")[: len(grid.steps)]
    volumes: list[Polynomial] = []
    for participant in participants:
        branch = participant.branch
        assert branch.inverse is not None
        parameters = []
        for inverse in branch.inverse:
            base = sum((a * b for a, b in zip(inverse[:3], grid.origin, strict=True)), inverse[3])
            terms = {(0,) * len(variables): base}
            for i, step in enumerate(grid.steps):
                powers = tuple(int(i == j) for j in range(len(variables)))
                terms[powers] = sum((a * b for a, b in zip(inverse[:3], step.delta, strict=True)), Fraction(0))
            parameters.append(Polynomial.create(variables, terms))
        if not branch.domain_valid:
            msg = "A branch has an unsupported domain predicate."
            raise RegionArithmeticError(msg)
        comparisons: list[Predicate] = [check for check, _ in branch.volume_checks]
        if branch.domain is not None:
            comparisons.append(branch.domain)
        while comparisons:
            check = comparisons.pop()
            if isinstance(check, Comparison):
                left, right = (_grid_value(value, tuple(parameters), variables) for value in (check.left, check.right))
                yield left.add(right.scale(Fraction(-1)))
            else:
                comparisons.extend(check.children)
        if branch.volume is not None:
            volume = _grid_value(DomainValue(branch.volume), tuple(parameters), variables)
            if any(c.denominator != 1 for _, c in volume.terms):
                msg = "Volume integrality requires a finer opening grid."
                raise RegionArithmeticError(msg)
            yield volume
            volumes.append(volume)
    for a, b in combinations(volumes, 2):
        yield a.add(b.scale(Fraction(-1)))


def _grid_value(value: DomainValue, parameters: tuple[Polynomial, ...], variables: tuple[str, ...]) -> Polynomial:
    poly = _polynomial(substitute_formula(value.expression, parameters, variables=variables))
    if value.modulus is None:
        return poly
    if any(c.denominator != 1 or (any(powers) and c.numerator % value.modulus) for powers, c in poly.terms):
        msg = "A modulo predicate needs a finer multidimensional grid."
        raise RegionArithmeticError(msg)
    return Polynomial.constant(variables, poly.evaluate((0,) * len(variables)) % value.modulus)


def _grid_result(opening: Opening, grid: OpeningGrid, participants: Iterable[_Branch]) -> DoorWinningRegion | None:
    # Rank at an undated opening. Explicitly dated configurations are checked as
    # exact points, including when a dated exception occurs at the grid's origin.
    branches_at_grid: dict[int, set[int]] = defaultdict(set)
    participants = tuple(participants)
    for participant in participants:
        branches_at_grid[participant.source.candidate.build_id].add(participant.branch.index)
    sources: dict[int, CandidateBuild] = {}
    for participant in participants:
        source = participant.source
        if source.candidate.build_id in sources:
            continue
        document = source.parameterization
        assert document is not None
        keep = branches_at_grid[source.candidate.build_id]
        branches = tuple(
            b.model_copy(update={"completions": ()}) if i in keep else ExpansionBranch()
            for i, b in enumerate(document.branches)
        )
        sources[source.candidate.build_id] = replace(
            source, parameterization=document.model_copy(update={"branches": branches})
        )
    winner = _at(opening, tuple(sources.values()))
    return winner.model_copy(update={"domain": grid}) if winner else None
