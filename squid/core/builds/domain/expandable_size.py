"""Opening sizes read from and written to the expansion document, one axis at a time.

`ExpandableSize` recognizes the simplest document, one adjustable axis, for titles and the
record solver. Editors use `read_axis` and `with_axis`, which accept any document and change
only the axis they are given, so evidence and formulas they don't show are kept.
"""

import re
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator
from pydantic_core import PydanticCustomError

from squid.core.builds.domain.expansion import DoorParameterization, ExpansionBranch, ExpansionFact, ExpansionParameter

type OpeningAxis = Literal["width", "height", "depth"]
type MaximumKind = Literal["unknown", "finite", "unbounded"]

OPENING_AXES: tuple[OpeningAxis, ...] = ("width", "height", "depth")
_PARAMETER = "n"
_AXIS_PARAMETERS: dict[OpeningAxis, str] = {"width": "w", "height": "h", "depth": "d"}
_INVALID_VALUE = "value_error"
_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


class ExpandableSize(ExpansionFact):
    """One adjustable dimension of the opening, independent of the measured sample."""

    axis: OpeningAxis
    minimum: int = Field(strict=True, ge=1)
    maximum_kind: MaximumKind = "unknown"
    maximum: int | None = Field(default=None, strict=True, ge=1)
    step: int = Field(default=1, strict=True, ge=1)

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if (self.maximum_kind == "finite") != (self.maximum is not None):
            msg = "Enter a maximum only for a finite range."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        if self.maximum is not None and (self.maximum < self.minimum or (self.maximum - self.minimum) % self.step):
            msg = "The maximum must be reachable from the minimum using the step."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self

    def to_expansion(self) -> DoorParameterization:
        formulas: dict[str, str | None] = {"opening_width": None, "opening_height": None, "opening_depth": None}
        formulas[f"opening_{self.axis}"] = _PARAMETER
        return DoorParameterization(
            parameters=(
                ExpansionParameter(
                    name=_PARAMETER,
                    minimum=self.minimum,
                    maximum_kind=self.maximum_kind,
                    maximum=self.maximum,
                    initial_steps=(),
                    repeating_steps=(self.step,),
                ),
            ),
            branches=(ExpansionBranch.model_validate(formulas),),
        )

    @classmethod
    def from_expansion(cls, expansion: DoorParameterization | None) -> Self | None:
        """Recognize a simple size only when it round-trips without losing facts."""
        if expansion is None or len(expansion.parameters) != 1 or len(expansion.branches) != 1:
            return None
        parameter, branch = expansion.parameters[0], expansion.branches[0]
        if not parameter.minimum or parameter.repeating_steps is None or len(parameter.repeating_steps) != 1:
            return None
        for axis in OPENING_AXES:
            if getattr(branch, f"opening_{axis}") == _PARAMETER:
                break
        else:
            return None
        if parameter.maximum is not None and (parameter.maximum - parameter.minimum) % parameter.repeating_steps[0]:
            return None
        size = cls(
            axis=axis,
            minimum=parameter.minimum,
            maximum_kind=parameter.maximum_kind,
            maximum=parameter.maximum,
            step=parameter.repeating_steps[0],
        )
        return size if size.to_expansion() == expansion else None


@dataclass(frozen=True, slots=True)
class FixedAxis:
    """Every configuration has this opening size on the axis; None when the source never says."""

    size: int | None


class AdjustableAxis(ExpansionFact):
    """The axis follows one parameter through a range.

    A None minimum or step means the source doesn't say. The step applies from the minimum;
    documents with uneven steps read as `FormulaAxis` instead.
    """

    parameter: str = Field(min_length=1, max_length=64, pattern=rf"^{_NAME.pattern}$")
    minimum: int | None = Field(default=None, strict=True, ge=1)
    maximum_kind: MaximumKind = "unknown"
    maximum: int | None = Field(default=None, strict=True, ge=1)
    step: int | None = Field(default=1, strict=True, ge=1)

    @model_validator(mode="after")
    def validate_range(self) -> Self:
        if (self.maximum_kind == "finite") != (self.maximum is not None):
            msg = "Enter a maximum only for a finite range."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        if self.minimum is not None and self.maximum is not None:
            if self.maximum < self.minimum:
                msg = "The maximum cannot be smaller than the minimum."
                raise PydanticCustomError(_INVALID_VALUE, msg)
            if self.step is not None and (self.maximum - self.minimum) % self.step:
                msg = "The maximum must be reachable from the minimum using the step."
                raise PydanticCustomError(_INVALID_VALUE, msg)
        return self


@dataclass(frozen=True, slots=True)
class FormulaAxis:
    """The axis follows an expression, or a parameter with uneven steps, edited as a formula."""

    expression: str


@dataclass(frozen=True, slots=True)
class VariedAxis:
    """Variants disagree about this axis, so each variant states its own formula."""


type AxisSize = FixedAxis | AdjustableAxis | FormulaAxis | VariedAxis


def read_axis(expansion: DoorParameterization | None, axis: OpeningAxis) -> AxisSize:
    """How `expansion` sizes one opening axis.

    A document without variants, or one whose variants leave the axis unstated, is fixed at an
    unknown size.
    """
    if expansion is None:
        return FixedAxis(None)
    formulas = {getattr(branch, f"opening_{axis}") for branch in expansion.branches}
    if len(formulas) > 1:
        return VariedAxis()
    formula = next(iter(formulas), None)
    if formula is None:
        return FixedAxis(None)
    text = formula.strip()
    if text.isdecimal():
        try:
            value = int(text)
        except ValueError:
            return FormulaAxis(formula)
        if value > 0:
            return FixedAxis(value)
    parameter = next((item for item in expansion.parameters if item.name == text), None)
    if parameter is None or not _even_steps(parameter) or parameter.minimum == 0:
        return FormulaAxis(formula)
    try:
        return AdjustableAxis(
            parameter=parameter.name,
            minimum=parameter.minimum,
            maximum_kind=parameter.maximum_kind,
            maximum=parameter.maximum,
            step=parameter.repeating_steps[0] if parameter.repeating_steps else None,
        )
    except ValidationError:
        # Source facts allow parameter names and bounds the simple editor cannot represent.
        return FormulaAxis(formula)


def with_axis(
    expansion: DoorParameterization | None,
    axis: OpeningAxis,
    size: FixedAxis | AdjustableAxis,
    measured: tuple[int | None, int | None, int | None] = (None, None, None),
) -> DoorParameterization | None:
    """Return `expansion` with one axis sized as `size` in every variant.

    Making an axis adjustable starts a document when there is none, and fixes the axes it leaves
    unstated at the `measured` opening, since Squid reads an unstated width or height as unknown
    and an unstated depth as one block. A parameter the axis no longer uses is removed unless a formula
    still names it. Returns None once the document states nothing at all, which means "not
    expandable".
    """
    current = expansion or DoorParameterization()
    branches = current.branches or (ExpansionBranch(),)
    parameters = list(current.parameters)
    if isinstance(size, AdjustableAxis):
        previous = read_axis(current, axis)
        name = previous.parameter if isinstance(previous, AdjustableAxis) else size.parameter
        if not isinstance(previous, AdjustableAxis) and name in {item.name for item in parameters}:
            name = _free_name(name, {item.name for item in parameters})
        index = next((i for i, item in enumerate(parameters) if item.name == name), None)
        existing = parameters[index] if index is not None else ExpansionParameter(name=name)
        updated = existing.model_copy(
            update={
                "minimum": size.minimum,
                "maximum_kind": size.maximum_kind,
                "maximum": size.maximum,
                "initial_steps": None if size.step is None else (),
                "repeating_steps": None if size.step is None else (size.step,),
            }
        )
        if index is None:
            parameters.append(updated)
        else:
            parameters[index] = updated
        formula: str | None = name
    else:
        formula = str(size.size) if size.size is not None else None
    previously_used = {name for branch in branches for name in _names(branch)}
    branches = tuple(branch.model_copy(update={f"opening_{axis}": formula}) for branch in branches)
    if isinstance(size, AdjustableAxis):
        for other, value in zip(OPENING_AXES, measured, strict=True):
            if other != axis and value is not None and read_axis(current, other) == FixedAxis(None):
                branches = tuple(branch.model_copy(update={f"opening_{other}": str(value)}) for branch in branches)
    used = {name for branch in branches for name in _names(branch)}
    removed = previously_used - used
    parameters = [item for item in parameters if item.name not in removed]
    edited = DoorParameterization.model_validate(
        current.model_copy(update={"parameters": tuple(parameters), "branches": branches}).model_dump()
    )
    return None if _states_nothing(edited) else edited


class FixedOpening(ExpansionFact):
    size: int | None = Field(strict=True, ge=1)


class OpeningEdit(DoorParameterization):
    """Pending axis choices on a draft document, applied before storing the answer."""

    axis_edits: dict[OpeningAxis, FixedOpening | AdjustableAxis]
    measured: tuple[int | None, int | None, int | None]

    def apply(self) -> DoorParameterization | None:
        document: DoorParameterization | None = DoorParameterization.model_validate(
            self.model_dump(exclude={"axis_edits", "measured"})
        )
        for axis, size in self.axis_edits.items():
            choice = FixedAxis(size.size) if isinstance(size, FixedOpening) else size
            document = with_axis(document, axis, choice, self.measured)
        return None if document is None or _states_nothing(document) else document


def default_parameter(axis: OpeningAxis) -> str:
    """The parameter name a newly adjustable axis gets, such as `w` for the width."""
    return _AXIS_PARAMETERS[axis]


def _even_steps(parameter: ExpansionParameter) -> bool:
    if parameter.repeating_steps is None:
        return parameter.initial_steps in (None, ())
    return parameter.initial_steps in (None, ()) and len(parameter.repeating_steps) == 1


def _free_name(name: str, taken: set[str]) -> str:
    return next(f"{name}{number}" for number in range(2, 100) if f"{name}{number}" not in taken)


def _names(branch: ExpansionBranch) -> set[str]:
    texts = [
        branch.opening_width,
        branch.opening_height,
        branch.opening_depth,
        branch.domain,
        branch.claimed_record_domain,
        branch.volume,
        *(timing.expression for timing in branch.timings),
    ]
    if (dimensions := branch.build_dimensions) is not None:
        texts.extend(str(value) for value in (dimensions.width, dimensions.height, dimensions.depth))
    return {name for text in texts if text for name in _NAME.findall(text)}


def _states_nothing(expansion: DoorParameterization) -> bool:
    # Fixed opening sizes alone say nothing the measured opening doesn't.
    sizes = {"opening_width": None, "opening_height": None, "opening_depth": None}
    return (
        not expansion.parameters
        and not expansion.evidence
        and expansion.raw_description is None
        and all(isinstance(read_axis(expansion, axis), FixedAxis) for axis in OPENING_AXES)
        and all(branch.model_copy(update=sizes) == ExpansionBranch() for branch in expansion.branches)
    )
