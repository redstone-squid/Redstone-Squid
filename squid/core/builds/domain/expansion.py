"""Source-stated expandable-door facts, independent of any arithmetic solver.

Expressions retain source syntax and are not executable or computationally
validated. Missing bounds and steps remain unknown. Formula variants describe
alternative constructions or phases; their overlap is not resolved at ingestion.
"""

import re
from collections.abc import Iterable
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from squid.core.snowflake import Snowflake

_INVALID_VALUE = "value_error"

SourceText = Annotated[str, Field(min_length=1, max_length=10_000)]
PositiveInteger = Annotated[int, Field(strict=True, ge=1)]


class ExpansionFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpansionEvidence(ExpansionFact):
    """A source excerpt supporting the surrounding expansion facts."""

    source_message_id: Snowflake
    text: SourceText


class ExpansionParameter(ExpansionFact):
    """A named parameter's meaning and optional integer progression.

    minimum is the starting value when steps are supplied. initial_steps happen
    once, then repeating_steps cycle. None means the sequence was not specified;
    an empty initial_steps tuple explicitly means no initial exceptions.
    """

    name: Annotated[str, Field(min_length=1, max_length=64)]
    meaning: SourceText | None = None
    minimum: int | None = Field(default=None, strict=True, ge=0)
    maximum_kind: Literal["unknown", "finite", "unbounded"] = "unknown"
    maximum: int | None = Field(default=None, strict=True, ge=0)
    initial_steps: tuple[PositiveInteger, ...] | None = Field(default=None, max_length=64)
    repeating_steps: tuple[PositiveInteger, ...] | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        if (self.maximum_kind == "finite") != (self.maximum is not None):
            msg = "A finite maximum requires a value; unknown and unbounded maxima must omit it."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            msg = "The minimum cannot exceed the maximum."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self


class ExpansionTiming(ExpansionFact):
    """A source timing formula; its units and variant are not inferred from a sample."""

    method: Literal["opening", "opening_visible", "closing", "closing_visible", "opening_reset", "closing_reset"]
    expression: SourceText
    unit: Literal["game_tick", "redstone_tick", "second", "unknown"] = "unknown"
    variant: SourceText | None = None


type BuildAxis = PositiveInteger | SourceText


class ExpansionBuildDimensions(ExpansionFact):
    """Physical wiring extents for one configuration, in width, height, depth order."""

    width: BuildAxis | None = None
    height: BuildAxis | None = None
    depth: BuildAxis | None = None

    @model_validator(mode="after")
    def require_axis(self) -> Self:
        if self.width is None and self.height is None and self.depth is None:
            msg = "State at least one physical dimension."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self


class ExpansionVariantFacts(ExpansionFact):
    """One construction or phase, including any source-claimed record domain."""

    label: SourceText | None = None
    opening_width: SourceText | None = None
    opening_height: SourceText | None = None
    opening_depth: SourceText | None = None
    domain: SourceText | None = None
    build_dimensions: ExpansionBuildDimensions | None = None
    volume: SourceText | None = None
    timings: tuple[ExpansionTiming, ...] = Field(default=(), max_length=64)
    claimed_record_domain: SourceText | None = None
    completion_time: SourceText | None = None
    evidence: tuple[ExpansionEvidence, ...] = Field(default=(), max_length=64)

    def opening_formula(self) -> str | None:
        """The opening as the submitter's axis formulas, such as `(2n+1) x 3`, or None when none is known.

        Compound formulas get parentheses, unknown axes show `?`, and a depth of 1 is left out.
        """
        axes = (self.opening_width, self.opening_height, self.opening_depth)
        if not any(axes):
            return None
        return _product(axes[:2] if self.opening_depth in (None, "1") else axes)

    def volume_formula(self) -> str | None:
        """The stated volume, or else the physical dimensions as a product when all three are stated."""
        dimensions = self.reported_build_dimensions()
        if dimensions is not None and None not in (axes := (dimensions.width, dimensions.height, dimensions.depth)):
            return self.volume if self.build_dimensions and self.volume else _product(map(str, axes))
        return self.volume if dimensions is None or self.build_dimensions else None

    def reported_build_dimensions(self) -> ExpansionBuildDimensions | None:
        """Read older variants whose evidence labels a dimension triple as Size."""
        if self.build_dimensions is not None or self.volume is None:
            return self.build_dimensions
        if not any(
            re.fullmatch(r"size\s*:\s*" + re.escape(self.volume), item.text.strip(), re.I) for item in self.evidence
        ):
            return None
        # Legacy inference stored compact triples in volume. Only recover simple
        # unambiguous axes; arbitrary products may include a variable named x.
        axis = r"([1-9][0-9]{0,9}|[a-wyzA-WYZ]|\([a-wyzA-WYZ0-9 +*/-]+\))"
        match = re.fullmatch(r"\s*[x\N{MULTIPLICATION SIGN}]\s*".join([axis] * 3), self.volume)
        if match is None:
            return None
        axes = [int(value) if value.isdigit() else value for value in match.groups()]
        return ExpansionBuildDimensions(width=axes[0], height=axes[1], depth=axes[2])


def _product(axes: Iterable[str | None]) -> str:
    """Join axes with multiplication signs, bracketing sums and products such as `2n+1` but not `ceil(n/2)`."""

    def factor(axis: str) -> str:
        bare = axis
        while (outer := re.sub(r"\([^()]*\)", "", bare)) != bare:
            bare = outer
        return f"({axis})" if re.search(r".[-+−*/]", bare) else axis  # noqa: RUF001

    return " \N{MULTIPLICATION SIGN} ".join("?" if axis is None else factor(axis) for axis in axes)


class ExpansionCompletion(ExpansionFact):
    """Dated evidence for this construction at one exact opening."""

    opening: tuple[PositiveInteger, PositiveInteger, PositiveInteger]
    completed_at: AwareDatetime
    evidence: ExpansionEvidence


class ExpansionVariant(ExpansionVariantFacts):
    completions: tuple[ExpansionCompletion, ...] = Field(default=(), max_length=64)


class ExpansionFormulas(ExpansionFact):
    """Versioned source facts retained even when too incomplete for computation.

    A null document means no structured expansion facts, not proof that the door
    is fixed-size. Raw descriptions preserve syntax or qualifications that the
    structured fields cannot express. Source record claims are never official
    record results. Replace the whole immutable document when editing it.
    """

    schema_version: Literal[1] = 1
    raw_description: SourceText | None = None
    parameters: tuple[ExpansionParameter, ...] = Field(default=(), max_length=16)
    branches: tuple[ExpansionVariant, ...] = Field(default=(), max_length=64)
    """The door's variants, under the name that edit history and submitted drafts store."""
    evidence: tuple[ExpansionEvidence, ...] = Field(default=(), max_length=64)

    def for_variation(self) -> Self:
        """Keep construction formulas without inheriting the predecessor's evidence or claims."""
        variants: list[ExpansionVariant] = []
        for variant in self.branches:
            dimensions = variant.reported_build_dimensions()
            legacy_size = dimensions is not None and variant.build_dimensions is None
            variants.append(
                variant.model_copy(
                    update={
                        "build_dimensions": dimensions,
                        "volume": None if legacy_size else variant.volume,
                        "claimed_record_domain": None,
                        "completion_time": None,
                        "completions": (),
                        "evidence": (),
                    }
                )
            )
        return self.model_copy(update={"branches": tuple(variants), "raw_description": None, "evidence": ()})

    @model_validator(mode="after")
    def unique_parameters(self) -> Self:
        names = [parameter.name for parameter in self.parameters]
        if len(names) != len(set(names)):
            msg = "Expansion parameter names must be unique."
            raise PydanticCustomError(_INVALID_VALUE, msg)
        return self
