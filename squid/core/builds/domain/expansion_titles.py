"""Compact opening descriptions from structured expansion facts."""

from dataclasses import dataclass

from squid.core.builds.domain.expandable_size import ExpandableSize
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.expansion_math import (
    Comparison,
    ExpressionError,
    ExpressionParser,
    Formula,
    Junction,
    Polynomial,
)
from squid.core.catalogue.domain.titles import OpeningConfiguration

type OpeningSample = tuple[int | None, int | None, int | None]


@dataclass(frozen=True, slots=True)
class OpeningTitle:
    size: str = ""
    formulas: tuple[OpeningConfiguration, ...] | None = None
    """Every configuration's opening, when `size` cannot express what the submitter gave."""
    even_parameter: str | None = None

    @classmethod
    def from_expansion(cls, sample: OpeningSample, expansion: ExpansionFormulas | None) -> OpeningTitle:
        width, height, depth = sample
        if expansion is None:
            if depth in (None, 1):
                if width is None and height is not None:
                    return cls(f"{height} high")
                if height is None and width is not None:
                    return cls(f"{width} wide")
            return cls()

        basic = ExpandableSize.from_expansion(expansion)
        if basic is not None and depth in (None, 1):
            if basic.axis == "width" and height is not None:
                return cls(f"{height} high")
            if basic.axis == "height" and width is not None:
                return cls(f"{width} wide")

        opening_texts = {
            (variant.opening_width, variant.opening_height, variant.opening_depth) for variant in expansion.branches
        }
        formulas = tuple(
            OpeningConfiguration(formula, variant.label, variant.domain)
            for variant in expansion.branches
            if (formula := variant.opening_formula()) is not None
        )
        if not formulas and not expansion.raw_description:
            formulas = None
        try:
            parser = ExpressionParser(tuple(parameter.name for parameter in expansion.parameters))
            openings = {
                (parser.formula(w), parser.formula(h), parser.formula(d if d is not None else "1"))
                for w, h, d in opening_texts
                if w is not None and h is not None
            }
        except ExpressionError:
            return cls(formulas=formulas)
        if len(openings) != 1 or any(w is None or h is None for w, h, _ in opening_texts):
            return cls(formulas=formulas)
        (opening,) = openings
        w, h, d = opening
        rendered = tuple(_compact_axis(axis) for axis in opening)
        if any(value is None for value in rendered) or not any(axis.degree for axis in opening):
            return cls(formulas=formulas)
        width_text, height_text, depth_text = rendered
        if depth_text == "1":
            if w.degree == 0:
                return cls(f"{width_text} wide")
            if h.degree == 0:
                return cls(f"{height_text} high")
        axes = rendered[:2] if d.degree == 0 and depth_text == "1" else rendered
        even = None
        if w == h and width_text and any(parameter.name == width_text for parameter in expansion.parameters):
            if all(_even_domain(parser, variant.domain, w) for variant in expansion.branches):
                even = width_text
            parameter = next(parameter for parameter in expansion.parameters if parameter.name == width_text)
            if (
                parameter.minimum is not None
                and parameter.minimum % 2 == 0
                and parameter.initial_steps is not None
                and parameter.repeating_steps
                and all(step % 2 == 0 for step in (*parameter.initial_steps, *parameter.repeating_steps))
            ):
                even = width_text
        return cls(" \N{MULTIPLICATION SIGN} ".join(str(axis) for axis in axes), even_parameter=even)


def _compact_axis(formula: Formula) -> str | None:
    if not isinstance(formula, Polynomial) or formula.degree > 1 or len(formula.terms) > 3:
        return None
    parts: list[str] = []
    for powers, coefficient in reversed(formula.terms):
        if coefficient.denominator != 1 or abs(coefficient) > 999:
            return None
        name = formula.variables[powers.index(1)] if any(powers) else ""
        if len(name) > 4:
            return None
        magnitude = "" if name and abs(coefficient) == 1 else str(abs(coefficient))
        sign = "-" if coefficient < 0 else "+" if parts else ""
        parts.append(f"{sign}{magnitude}{name}")
    value = "".join(parts) or "0"
    return f"({value})" if len(parts) > 1 else value


def _even_domain(parser: ExpressionParser, source: str | None, variable: Formula) -> bool:
    if source is None:
        return False
    try:
        predicate = parser.predicate(source)
    except ExpressionError:
        return False
    if isinstance(predicate, Junction) and predicate.operator == "and" and len(predicate.children) == 1:
        (predicate,) = predicate.children
    if not isinstance(predicate, Comparison) or predicate.operator != "eq":
        return False
    left, right = predicate.left, predicate.right
    if right.modulus is not None:
        left, right = right, left
    return (
        left.modulus == 2
        and left.expression == variable
        and right.modulus is None
        and isinstance(right.expression, Polynomial)
        and not right.expression.terms
    )
