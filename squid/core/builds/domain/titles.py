"""Catalogue and display title formatting for individual builds."""

import re
from collections import defaultdict
from collections.abc import Sequence
from math import gcd

from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.expansion_titles import OpeningTitle
from squid.core.builds.domain.measurements import Dimensions
from squid.core.builds.models import Build, Door, Entrance, Extender, FlyingMachine, OtherBuild, Utility
from squid.core.catalogue.domain import DoorCategory, ExtenderCategory, FormattedTitle, RulesTitleFormatter, TitleTag
from squid.core.catalogue.domain.titles import TitleTerm
from squid.core.schematics.domain.flight import MovementMode
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.domain.official import Expansion
from squid.core.tags.official import OFFICIAL_TAGS

from .tags import RESTRICTION_FIELD_BY_TYPE

_SHOWCASE_QUALIFIER = re.compile(r"(?:\d+\.\d+\s*s|\d+\s*[Bb]locks)")


def format_build_category(build: Build) -> FormattedTitle:
    """Format the canonical category title without individual-build decoration.

    Terms come from the build's restriction and pattern tags plus its unresolved names, so edited
    names show once saving has resolved them into tags.
    """
    # Grouped by restriction field, with patterns under "patterns".
    terms: defaultdict[str, list[TitleTerm]] = defaultdict(list)
    for definition in (tag.definition for tag in build.display_tags):
        if definition.semantic_kind is TagSemanticKind.PATTERN:
            field = "patterns"
        elif definition.semantic_kind is TagSemanticKind.RESTRICTION:
            field = RESTRICTION_FIELD_BY_TYPE.get(definition.restriction_type or "", "miscellaneous_restrictions")
        else:
            continue
        terms[field].append(
            TitleTag(
                definition.display_name,
                definition.id,
                definition.stable_key,
                definition.title_rank,
                tuple(sorted((row.locale, row.label) for row in definition.translations)),
            )
        )
    unresolved = build.unresolved
    for field in RESTRICTION_FIELD_BY_TYPE.values():
        terms[field] += unresolved.restriction_names(field)
    terms["patterns"] += unresolved.patterns
    wiring = tuple(terms["wiring_placement_restrictions"])
    components = tuple(terms["component_restrictions"])
    miscellaneous = tuple(
        term
        for term in terms["miscellaneous_restrictions"]
        if isinstance(term, TitleTag) or not _SHOWCASE_QUALIFIER.match(term)
    )
    patterns = tuple(terms["patterns"])
    formatter = RulesTitleFormatter()
    match build:
        case Door():
            declared = [tag for term in wiring if isinstance(term, TitleTag) and (tag := OFFICIAL_TAGS.get(term.key))]
            kinds = {tag.expansion for tag in declared}
            # The most specific assigned expansion names the door.
            expansion = next(
                (kind for kind in (Expansion.INFINITE, Expansion.FINITE, Expansion.EXPANDABLE) if kind in kinds), None
            )
            form = build.form
            pictured = form.pictured.door_dimensions
            if isinstance(form, ExpandableDoor):
                if form.formulas is not None and expansion in (None, Expansion.EXPANDABLE):
                    unbounded = NormalizedExpansion.from_source(form.formulas).proves_unbounded_opening()
                    expansion = Expansion.INFINITE if unbounded else Expansion.EXPANDABLE
                opening = OpeningTitle.from_expansion(pictured, form.formulas)
            else:
                expansion = None
                opening = OpeningTitle(_opening_size(pictured))
            return formatter.format_door(
                DoorCategory(
                    wiring_restrictions=wiring,
                    animated_restrictions=tuple(terms["animated_restrictions"]),
                    size=opening.size,
                    expansion=expansion,
                    expansion_note=f"{opening.even_parameter} even" if opening.even_parameter else None,
                    opening=opening.formulas,
                    types=patterns,
                    orientation=build.orientation,
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
        case Extender():
            return formatter.format_extender(
                ExtenderCategory(
                    wiring_restrictions=wiring,
                    orientation=build.orientation or "Unknown direction",
                    length=build.extension_length,
                    types=patterns,
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
        case FlyingMachine():
            return formatter.format_generic(
                _flying_machine_noun(build.modes),
                wiring=wiring,
                animated=tuple(terms["animated_restrictions"]),
                patterns=patterns,
                components=components,
                miscellaneous=miscellaneous,
            )
        case Utility() | Entrance() | OtherBuild():
            return formatter.format_generic(
                None if patterns and isinstance(build, Entrance | Utility) else build.category.value.capitalize(),
                size=_opening_size(build.door_dimensions)
                if isinstance(build, Entrance) and (build.door_width or build.door_height)
                else None,
                wiring=wiring,
                animated=tuple(terms["animated_restrictions"]),
                patterns=patterns,
                components=components,
                miscellaneous=miscellaneous,
            )
        case _:
            msg = f"Title grammar does not support {build.category or 'uncategorized builds'}."
            raise NotImplementedError(msg)


def _flying_machine_noun(modes: Sequence[MovementMode]) -> str:
    """Such as `2-way Horizontal Flying Machine 5 b/s`. The speed is the fastest mode's."""
    if not modes:
        return "Flying Machine"
    directions = {mode.direction.capitalize() for mode in modes}
    ways = len({tuple(step // gcd(*mode.displacement) for step in mode.displacement) for mode in modes})
    return " ".join(
        (
            *((f"{ways}-way",) if ways > 1 else ()),
            *(directions if len(directions) == 1 else ()),
            f"Flying Machine {max(mode.speed for mode in modes):.3g} b/s",
        )
    )


def _opening_size(opening: Dimensions) -> str:
    width, height, depth = opening
    sides = (width, height, depth) if depth and depth > 1 else (width, height)
    return "x".join("?" if side is None else str(side) for side in sides)
