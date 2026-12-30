"""Normalize source claims and evaluate individual opening configurations.

Normalization compiles the supported syntax without changing source documents.
Evaluation proves membership at one integer opening size, then evaluates volume
and timing separately. It neither proves validity over an entire family nor
publishes records. Alternative variants remain separate configurations.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from functools import lru_cache
from itertools import accumulate, product
from math import prod

from squid.core.builds.domain.expandable_size import ExpandableSize
from squid.core.builds.domain.expansion import ExpansionFormulas, ExpansionParameter, ExpansionVariant
from squid.core.builds.domain.expansion_math import (
    MAX_BITS,
    ArithmeticFormula,
    Comparison,
    DomainValue,
    ExpressionError,
    ExpressionParser,
    Formula,
    Polynomial,
    Predicate,
    RoundedFormula,
    scale_formula,
)
from squid.core.builds.domain.expansion_titles import OpeningSample, OpeningTitle
from squid.core.builds.domain.openings import OpeningGrid, OpeningGridError, OpeningStep

_TIMING_METHODS = ("opening", "opening_visible", "closing", "closing_visible", "opening_reset", "closing_reset")
_UNIT_SCALES = {"game_tick": 1, "redstone_tick": 2, "second": 20}


class PointStatus(StrEnum):
    """Whether one configuration exists at the evaluated opening.

    UNRESOLVED means the source makes a claim that does not settle this size:
    the size lies beyond an unknown bound, or the opening expressions use syntax
    the normalizer cannot invert. UNMAPPED means the opening width or height is absent,
    so the source never says which sizes the configuration has. Only SUPPORTED
    proves membership at this opening; callers decide how to handle uncertainty.
    """

    SUPPORTED = "supported"
    OUTSIDE_DOMAIN = "outside_domain"
    UNRESOLVED = "unresolved"
    UNMAPPED = "unmapped"


@dataclass(frozen=True, slots=True)
class ExpansionDiagnostic:
    """A source field that needs more facts or a more capable normalizer."""

    path: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class TimingFormula:
    expression: Formula
    source_path: str


@dataclass(frozen=True, slots=True)
class NormalizedVariant:
    index: int
    source: ExpansionVariant
    opening: tuple[Formula, ...]
    # False when the source omits the opening width or height, as opposed to
    # stating one the normalizer cannot use. An omitted depth means one block.
    opening_stated: bool
    inverse: tuple[tuple[Fraction, ...], ...] | None
    domain: Predicate | None
    domain_valid: bool
    volume: Formula | None
    volume_checks: tuple[tuple[Comparison, ExpansionDiagnostic], ...]
    timings: tuple[tuple[TimingFormula | None, ...], ...]
    diagnostics: tuple[ExpansionDiagnostic, ...]

    def opening_at(
        self, parameters: tuple[ExpansionParameter, ...], values: tuple[int, ...]
    ) -> tuple[int, int, int] | None:
        """The opening these parameter values give, or None when they aren't known to be supported."""
        if self.inverse is None or not self.domain_valid:
            return None
        if not all(_contains(parameter, value) for parameter, value in zip(parameters, values, strict=True)):
            return None
        try:
            if self.domain is not None and not self.domain.evaluate(values):
                return None
            width, height, depth = (axis.evaluate(values) for axis in self.opening)
        except ExpressionError:
            return None
        if any(side.denominator != 1 or side < 1 for side in (width, height, depth)):
            return None
        return width.numerator, height.numerator, depth.numerator

    def opening_grids(self, parameters: tuple[ExpansionParameter, ...], *, most: int) -> tuple[OpeningGrid, ...]:
        """The openings `parameters` give, before `domain` narrows them.

        Raise `OpeningGridError` when they don't form grids, as when two parameters change one side
        or a limit isn't known, and `ExpressionError` when they need more than `most` grids.
        """
        axes: list[Polynomial] = []
        for axis in self.opening:
            if not isinstance(axis, Polynomial) or axis.degree > 1:
                msg = "A symbolic opening grid requires affine opening expressions."
                raise OpeningGridError(msg)
            axes.append(axis)
        spans = [tuple(_parameter_spans(parameter)) for parameter in parameters]
        if prod(map(len, spans)) > most:
            msg = "A parameter domain exceeds the grid count limit."
            raise ExpressionError(msg)
        return tuple(grid for domain in product(*spans) if (grid := _opening_grid(axes, domain)) is not None)


@dataclass(frozen=True, slots=True)
class NormalizedExpansion:
    """Compiled claims with their original document and variant diagnostics."""

    source: ExpansionFormulas
    variants: tuple[NormalizedVariant, ...]
    diagnostics: tuple[ExpansionDiagnostic, ...] = ()

    @classmethod
    def from_source(cls, source: ExpansionFormulas) -> NormalizedExpansion:
        # Pydantic generates the hash of this frozen document at runtime.
        return cls._compile(source)  # pyright: ignore[reportArgumentType]

    @classmethod
    @lru_cache(maxsize=1024)
    def _compile(cls, source: ExpansionFormulas) -> NormalizedExpansion:
        """Compile supported claims; failures stay attached to their source fields.

        Source record-breaking domains and completion claims are not eligibility
        constraints. Only variant.domain and structured parameter domains restrict
        membership. Names are case-sensitive; prose meanings are not interpreted.
        """
        try:
            parser = ExpressionParser(tuple(parameter.name for parameter in source.parameters))
        except ExpressionError as error:
            return cls(source, (), (ExpansionDiagnostic("parameters", "unsupported", str(error)),))
        if not source.branches:
            return cls(source, (), (ExpansionDiagnostic("branches", "missing", "No configurations supplied."),))
        return cls(source, tuple(_normalize_variant(parser, variant, i) for i, variant in enumerate(source.branches)))

    @property
    def limits_known(self) -> bool:
        """Whether every parameter says which values it takes, from first to last."""
        return all(
            parameter.minimum is not None
            and parameter.maximum_kind != "unknown"
            and _settled_parameter(parameter).maximum == parameter.maximum
            for parameter in self.source.parameters
        )

    def proves_unbounded_opening(self) -> bool:
        """Recognize unbounded growth from a stated axis or an affine opening variant."""
        basic = ExpandableSize.from_expansion(self.source)
        if basic is not None:
            return basic.maximum_kind == "unbounded"
        if any(parameter.minimum is None for parameter in self.source.parameters):
            return False
        for index, parameter in enumerate(self.source.parameters):
            if parameter.maximum_kind != "unbounded" or not parameter.repeating_steps:
                continue
            if parameter.initial_steps is None:
                continue
            start = (parameter.minimum or 0) + sum(parameter.initial_steps)
            minima = tuple(p.minimum or 0 for p in self.source.parameters)
            point = (*minima[:index], start, *minima[index + 1 :])
            step = sum(parameter.repeating_steps)
            advanced = (*point[:index], point[index] + step, *point[index + 1 :])
            for variant in self.variants:
                if (
                    variant.domain is not None
                    or not variant.domain_valid
                    or not variant.opening_stated
                    or variant.inverse is None
                ):
                    continue
                if any(not isinstance(axis, Polynomial) or axis.degree > 1 for axis in variant.opening):
                    continue
                try:
                    origin = tuple(axis.evaluate(point) for axis in variant.opening)
                    increments = tuple(
                        axis.evaluate(advanced) - start for axis, start in zip(variant.opening, origin, strict=True)
                    )
                except ExpressionError:
                    continue
                if any(increments) and all(
                    start.denominator == delta.denominator == 1 and delta >= 0 and (delta > 0 or start > 0)
                    for start, delta in zip(origin, increments, strict=True)
                ):
                    return True
        return False

    def settled(self) -> ExpansionFormulas:
        """The source without claims that leave membership unresolved; equal to `source` when it has none.

        `evaluate` finds the same supported openings in both. A door that grows from 3 wide with no
        known limit keeps only 3 wide. Variants keep their indexes; one that can't be settled is
        emptied. A domain that only fails to evaluate at some openings is kept, so those openings
        stay unresolved.
        """
        parameters = tuple(_settled_parameter(parameter) for parameter in self.source.parameters)
        known = all(parameter.minimum is not None for parameter in parameters)
        variants = list(self.source.branches)
        for variant in self.variants:
            if variant.opening_stated and not (known and variant.inverse is not None and variant.domain_valid):
                variants[variant.index] = ExpansionVariant()
        return self.source.model_copy(update={"parameters": parameters, "branches": tuple(variants)})

    def review(self, sample: OpeningSample) -> ExpansionReview:
        """Check these facts against the measured opening, for an editor to show as warnings."""
        width, height, depth = sample
        diagnostics = [*self.diagnostics, *(issue for variant in self.variants for issue in variant.diagnostics)]
        status = None
        if width is not None and height is not None and width > 0 and height > 0 and (depth or 1) > 0:
            point = self.evaluate((width, height, depth or 1))
            statuses = {configuration.membership for configuration in point.configurations}
            status = next(
                (
                    candidate
                    for candidate in (
                        PointStatus.SUPPORTED,
                        PointStatus.UNRESOLVED,
                        PointStatus.OUTSIDE_DOMAIN,
                        PointStatus.UNMAPPED,
                    )
                    if candidate in statuses
                ),
                None,
            )
            diagnostics.extend(issue for configuration in point.configurations for issue in configuration.diagnostics)
        # Optional facts such as volume are reported missing when absent; only the opening
        # and timing units need an answer for the facts to mean something.
        kept = {
            (issue.path, issue.code): issue
            for issue in diagnostics
            if issue.code != "missing" or issue.path.endswith((".opening_width", ".opening_height", ".unit"))
        }
        return ExpansionReview(OpeningTitle.from_expansion(sample, self.source).size, status, tuple(kept.values()))

    def evaluate(self, opening: tuple[int, int, int]) -> PointEvaluation:
        """Evaluate each variant at a positive integer opening, without enumerating sizes.

        Unknown domains produce unresolved membership. Outside variants do not
        compete, and neither do unmapped ones, which lack an opening width or height.
        Supported variants may still have unknown volume or timings; callers must inspect
        metrics and diagnostics before ranking configurations.
        """
        if len(opening) != 3 or any(
            type(value) is not int or value <= 0 or value.bit_length() > MAX_BITS for value in opening
        ):
            msg = "Opening size requires three positive integers of at most 256 bits."
            raise ExpressionError(msg)
        return PointEvaluation(
            opening,
            tuple(_evaluate_variant(self, variant, opening) for variant in self.variants),
            self.diagnostics,
        )


@dataclass(frozen=True, slots=True)
class ExpansionReview:
    """What a door's expansion facts mean to the person editing them.

    `title` is the opening as build titles will show it, empty when the facts don't make one.
    `sample` says whether a configuration exists at the measured opening, None until the
    opening's width and height are known. `diagnostics` are fields Squid can't calculate with;
    they are kept as written but don't count toward records.
    """

    title: str
    sample: PointStatus | None
    diagnostics: tuple[ExpansionDiagnostic, ...]


@dataclass(frozen=True, slots=True)
class DoorConfiguration:
    """A door as one variant of its formulas builds it at an opening.

    A null variant index is a fixed door, or formulas without a usable variant. Supported
    membership does not imply known metrics. Volume is cumulative wiring volume. Timings
    are game ticks in Door Rules priority order, with None for unknown or invalid values.
    """

    variant_index: int | None
    membership: PointStatus
    parameters: tuple[tuple[str, int], ...] = ()
    volume: int | None = None
    timing_variants: tuple[tuple[int | None, ...], ...] = ()
    diagnostics: tuple[ExpansionDiagnostic, ...] = ()


@dataclass(frozen=True, slots=True)
class PointEvaluation:
    opening: tuple[int, int, int]
    configurations: tuple[DoorConfiguration, ...]
    diagnostics: tuple[ExpansionDiagnostic, ...] = ()

    @property
    def competes(self) -> bool:
        """Whether some variant is supported or unresolved here, as record categories count families."""
        return any(c.membership in (PointStatus.SUPPORTED, PointStatus.UNRESOLVED) for c in self.configurations)


def _inverse(opening: tuple[Formula, ...], count: int) -> tuple[tuple[Fraction, ...], ...]:
    """Find a rational left inverse of the affine map using Gaussian elimination.

    Only affine equations recover parameters. Remaining opening equations,
    including rounded expressions, are checked at evaluation.
    Requiring full column rank avoids hidden configuration searches.
    """
    if len(opening) != 3:
        msg = "All three opening dimensions must be known expressions."
        raise ExpressionError(msg)
    matrix: list[list[Fraction]] = []
    for axis, formula in enumerate(opening):
        if not isinstance(formula, Polynomial) or formula.degree > 1:
            continue
        coefficients = [Fraction(0)] * count
        constant = Fraction(0)
        for powers, value in formula.terms:
            if sum(powers) == 0:
                constant = value
            else:
                coefficients[powers.index(1)] = value
        matrix.append(coefficients + [Fraction(int(axis == i)) for i in range(3)] + [-constant])
    for column in range(count):
        pivot = next((row for row in range(column, len(matrix)) if matrix[row][column]), None)
        if pivot is None:
            msg = "The affine opening dimensions do not uniquely determine every declared parameter."
            raise ExpressionError(msg)
        matrix[column], matrix[pivot] = matrix[pivot], matrix[column]
        divisor = matrix[column][column]
        matrix[column] = [value / divisor for value in matrix[column]]
        for row in range(len(matrix)):
            if row != column:
                scalar = matrix[row][column]
                matrix[row] = [a - scalar * b for a, b in zip(matrix[row], matrix[column], strict=True)]
    return tuple(tuple(row[count:]) for row in matrix[:count])


def _normalize_variant(parser: ExpressionParser, source: ExpansionVariant, index: int) -> NormalizedVariant:
    diagnostics: list[ExpansionDiagnostic] = []
    prefix = f"branches[{index}]"

    def formula(value: str | None, field: str) -> Formula | None:
        if value is None:
            diagnostics.append(ExpansionDiagnostic(f"{prefix}.{field}", "missing", "No expression supplied."))
            return None
        try:
            return parser.formula(value)
        except ExpressionError as error:
            diagnostics.append(ExpansionDiagnostic(f"{prefix}.{field}", "unsupported", str(error)))
            return None

    opening = tuple(
        parsed
        for field in ("opening_width", "opening_height")
        if (parsed := formula(getattr(source, field), field)) is not None
    )
    if source.opening_depth is None:
        # Sizes written as "n x 3" leave depth out. Read them as one block deep,
        # as fixed doors without a stored opening depth are.
        opening += (Polynomial.constant(parser.variables, Fraction(1)),)
    elif (depth := formula(source.opening_depth, "opening_depth")) is not None:
        opening += (depth,)
    opening_stated = source.opening_width is not None and source.opening_height is not None
    inverse = None
    try:
        inverse = _inverse(opening, len(parser.variables))
    except ExpressionError as error:
        diagnostics.append(ExpansionDiagnostic(f"{prefix}.opening", "ambiguous_mapping", str(error)))
    domain = None
    domain_valid = True
    if source.domain is not None:
        try:
            domain = parser.predicate(source.domain)
        except ExpressionError as error:
            domain_valid = False
            diagnostics.append(ExpansionDiagnostic(f"{prefix}.domain", "unsupported", str(error)))
    dimensions = source.reported_build_dimensions()
    axes: list[Formula] = []
    volume_checks: list[tuple[Comparison, ExpansionDiagnostic]] = []
    if dimensions is not None:
        zero = DomainValue(Polynomial.constant(parser.variables, Fraction(0)))
        for name, extent in dimensions:
            axis = formula(str(extent) if extent is not None else None, f"build_dimensions.{name}")
            if axis is not None:
                axes.append(axis)
                volume_checks.append(
                    (
                        Comparison(DomainValue(axis), "gt", zero),
                        ExpansionDiagnostic(
                            f"{prefix}.build_dimensions.{name}", "invalid_value", "Physical extent must be positive."
                        ),
                    )
                )
    # In legacy variants a Size-labelled triple occupies the reported volume field.
    reported = None
    if dimensions is None or (source.build_dimensions is not None and source.volume is not None):
        reported = formula(source.volume, "volume")
    volume = reported
    if len(axes) == 3:
        # Round the cumulative wiring volume once, after multiplying all extents.
        area = ArithmeticFormula("multiply", axes[0], axes[1])
        volume = RoundedFormula(ArithmeticFormula("multiply", area, axes[2]), "ceil")
        if reported is not None:
            volume_checks.append(
                (
                    Comparison(DomainValue(volume), "eq", DomainValue(reported)),
                    ExpansionDiagnostic(
                        f"{prefix}.volume", "volume_conflict", "Volume disagrees with physical dimensions."
                    ),
                )
            )
    timings: dict[str | None, list[TimingFormula | None]] = {}
    seen: set[tuple[str | None, int]] = set()
    for i, timing in enumerate(source.timings):
        field = f"timings[{i}]"
        slot = _TIMING_METHODS.index(timing.method)
        empty_slots: list[TimingFormula | None] = [None] * 6
        slots = timings.setdefault(timing.variant, empty_slots)
        key = (timing.variant, slot)
        if key in seen:
            slots[slot] = None
            diagnostics.append(
                ExpansionDiagnostic(f"{prefix}.{field}", "duplicate", "Conflicting timing slot in one variant.")
            )
            continue
        seen.add(key)
        timing_formula = formula(timing.expression, field)
        if timing.unit not in _UNIT_SCALES:
            diagnostics.append(ExpansionDiagnostic(f"{prefix}.{field}.unit", "missing", "Timing unit is unknown."))
        elif timing_formula is not None:
            try:
                slots[slot] = TimingFormula(
                    scale_formula(timing_formula, Fraction(_UNIT_SCALES[timing.unit])), f"{prefix}.{field}.expression"
                )
            except ExpressionError as error:
                diagnostics.append(ExpansionDiagnostic(f"{prefix}.{field}", "unsupported", str(error)))
    return NormalizedVariant(
        index,
        source,
        opening,
        opening_stated,
        inverse,
        domain,
        domain_valid,
        volume,
        tuple(volume_checks),
        tuple(tuple(slots) for slots in timings.values()),
        tuple(diagnostics),
    )


def _parameter_spans(parameter: ExpansionParameter) -> Iterator[tuple[int, int, int | None]]:
    """A parameter's values as progressions: the first value, the increment, and how often it repeats."""
    start, maximum = parameter.minimum, parameter.maximum
    if start is None or parameter.maximum_kind == "unknown":
        msg = f"Parameter {parameter.name} has an unknown bound."
        raise OpeningGridError(msg)
    if maximum == start:
        yield start, 1, 0
        return
    if parameter.initial_steps is None or parameter.repeating_steps is None:
        msg = f"Parameter {parameter.name} has an unknown layer progression."
        raise OpeningGridError(msg)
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


def _opening_grid(axes: Sequence[Polynomial], domain: Sequence[tuple[int, int, int | None]]) -> OpeningGrid | None:
    """The openings one progression per parameter gives, or None when none has every side at least 1."""
    initial = tuple(low for low, _, _ in domain)
    base = tuple(axis.evaluate(initial) for axis in axes)
    if any(value.denominator != 1 for value in base):
        msg = "A symbolic opening grid must start at a whole opening."
        raise OpeningGridError(msg)
    origin = [int(value) for value in base]
    steps: list[OpeningStep] = []
    for i, (_, increment, last) in enumerate(domain):
        if last == 0:
            continue
        next_values = (*initial[:i], initial[i] + increment, *initial[i + 1 :])
        displacement = tuple(axis.evaluate(next_values) - v for axis, v in zip(axes, base, strict=True))
        if any(v.denominator != 1 or v < 0 for v in displacement):
            msg = "Symbolic opening grid steps must be nonnegative integers."
            raise OpeningGridError(msg)
        a, b, c = map(int, displacement)
        delta = (a, b, c)
        if not any(delta) or any(x and y for step in steps for x, y in zip(step.delta, delta, strict=True)):
            msg = "Two independent parameters vary the same opening coordinate."
            raise OpeningGridError(msg)
        # A parameter that starts at 0 can start with a side of 0, which is no opening.
        skipped = max(0, *(-((side - 1) // moved) for side, moved in zip(origin, delta, strict=True) if moved))
        if last is not None and skipped > last:
            return None
        origin = [side + skipped * moved for side, moved in zip(origin, delta, strict=True)]
        if last is None or skipped < last:
            steps.append(OpeningStep(delta=delta, last=None if last is None else last - skipped))
    if min(origin) < 1:
        return None
    steps.sort(key=lambda step: next(i for i, moved in enumerate(step.delta) if moved))
    return OpeningGrid(origin=(origin[0], origin[1], origin[2]), steps=tuple(steps))


def _contains(parameter: ExpansionParameter, value: int) -> bool | None:
    """Use known exclusions even when the rest of a domain is incomplete."""
    if parameter.maximum is not None and value > parameter.maximum:
        return False
    if parameter.minimum is None:
        return None
    if value < parameter.minimum:
        return False
    if value == parameter.minimum:
        return True
    if parameter.initial_steps is None:
        return None
    start = parameter.minimum
    for step in parameter.initial_steps:
        start += step
        if value < start:
            return False
        if value == start:
            return True if parameter.maximum_kind != "unknown" else None
    if parameter.repeating_steps is None:
        return None
    remainder = (value - start) % sum(parameter.repeating_steps)
    offset = 0
    supported = remainder == 0
    for step in parameter.repeating_steps:
        offset += step
        supported |= remainder == offset
    if not supported:
        return False
    return True if parameter.maximum_kind != "unknown" else None


def _settled_parameter(parameter: ExpansionParameter) -> ExpansionParameter:
    """Limit a parameter to the values `_contains` accepts, unless its minimum is unknown."""
    if parameter.minimum is None or parameter.maximum == parameter.minimum:
        return parameter
    last = parameter.minimum
    if parameter.maximum_kind != "unknown" and parameter.initial_steps is not None:
        if parameter.repeating_steps is not None:
            return parameter
        for step in parameter.initial_steps:
            if parameter.maximum is not None and last + step > parameter.maximum:
                break
            last += step
    return parameter.model_copy(
        update={
            "maximum_kind": "finite",
            "maximum": last,
            "initial_steps": parameter.initial_steps or (),
            # The limit stops the parameter before these steps could apply.
            "repeating_steps": parameter.repeating_steps or (1,),
        }
    )


def _evaluate_variant(
    expansion: NormalizedExpansion, variant: NormalizedVariant, opening: tuple[int, int, int]
) -> DoorConfiguration:
    if variant.inverse is None:
        status = PointStatus.UNRESOLVED if variant.opening_stated else PointStatus.UNMAPPED
        return DoorConfiguration(variant.index, status, diagnostics=variant.diagnostics)
    parameters = tuple(
        sum((coefficient * value for coefficient, value in zip(row, (*opening, 1), strict=True)), Fraction(0))
        for row in variant.inverse
    )
    if any(value.denominator != 1 for value in parameters):
        return DoorConfiguration(variant.index, PointStatus.OUTSIDE_DOMAIN)
    values = tuple(value.numerator for value in parameters)
    if tuple(formula.evaluate(values) for formula in variant.opening) != opening:
        return DoorConfiguration(variant.index, PointStatus.OUTSIDE_DOMAIN)
    assignments = tuple(
        (parameter.name, value) for parameter, value in zip(expansion.source.parameters, values, strict=True)
    )
    diagnostics = list(variant.diagnostics)
    membership = [
        _contains(parameter, value) for parameter, value in zip(expansion.source.parameters, values, strict=True)
    ]
    if False in membership:
        return DoorConfiguration(variant.index, PointStatus.OUTSIDE_DOMAIN, assignments)
    domain_valid = variant.domain_valid
    if variant.domain is not None:
        try:
            if not variant.domain.evaluate(values):
                return DoorConfiguration(variant.index, PointStatus.OUTSIDE_DOMAIN, assignments)
        except ExpressionError as error:
            domain_valid = False
            diagnostics.append(ExpansionDiagnostic(f"branches[{variant.index}].domain", "invalid_value", str(error)))
    for index, supported in enumerate(membership):
        if supported is None:
            diagnostics.append(
                ExpansionDiagnostic(
                    f"parameters[{index}]",
                    "incomplete_domain",
                    "Bounds or the layer progression do not establish this size.",
                )
            )
    if None in membership or not domain_valid:
        return DoorConfiguration(variant.index, PointStatus.UNRESOLVED, assignments, diagnostics=tuple(diagnostics))

    def measurement(formula: Formula | None, path: str, minimum: int | None) -> int | None:
        if formula is None:
            return None
        value = formula.evaluate(values)
        if value.denominator != 1 or (minimum is not None and value < minimum):
            diagnostics.append(
                ExpansionDiagnostic(path, "invalid_value", "Measurement must be integral and within its allowed range.")
            )
            return None
        return value.numerator

    prefix = f"branches[{variant.index}]"
    failed_checks = [issue for check, issue in variant.volume_checks if not check.evaluate(values)]
    diagnostics.extend(failed_checks)
    volume = None if failed_checks else measurement(variant.volume, f"{prefix}.volume", 1)
    timings = tuple(
        tuple(
            measurement(timing.expression, timing.source_path, 0 if slot < 4 else None) if timing is not None else None
            for slot, timing in enumerate(slots)
        )
        for slots in variant.timings
    )
    return DoorConfiguration(variant.index, PointStatus.SUPPORTED, assignments, volume, timings, tuple(diagnostics))
