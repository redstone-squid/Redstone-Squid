"""Catalogue and display title formatting for individual builds."""

import re
from collections import defaultdict

from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.expansion_titles import OpeningTitle
from squid.core.builds.models import Build, Door, Entrance, Extender, OtherBuild, Utility
from squid.core.catalogue.domain import DoorCategory, ExtenderCategory, FormattedTitle, RulesTitleFormatter, TitleTag
from squid.core.catalogue.domain.titles import OPENING_FORMULAS_NOTE, TitleTerm
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.domain.official import Expansion, Trait
from squid.core.tags.official import OFFICIAL_TAGS

from .tags import RESTRICTION_FIELD_BY_TYPE, UnresolvedTags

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
    unresolved = UnresolvedTags.read(build.extra_info)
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
            tileable = any(tag.has(Trait.TILEABLE) for tag in declared)
            if build.parameterization is not None and not tileable and expansion in (None, Expansion.EXPANDABLE):
                expansion = (
                    Expansion.INFINITE
                    if NormalizedExpansion.from_source(build.parameterization).proves_unbounded_opening()
                    else Expansion.EXPANDABLE
                )
            opening = (
                OpeningTitle.from_expansion(
                    (build.door_width, build.door_height, build.door_depth), build.parameterization
                )
                if expansion
                else OpeningTitle(_opening_size(build))
            )
            return formatter.format_door(
                DoorCategory(
                    wiring_restrictions=wiring,
                    animated_restrictions=tuple(terms["animated_restrictions"]),
                    size=opening.size,
                    expansion=expansion,
                    expansion_note=(
                        OPENING_FORMULAS_NOTE
                        if opening.has_formula_details
                        else f"{opening.even_parameter} even"
                        if opening.even_parameter
                        else None
                    ),
                    types=patterns,
                    orientation=build.orientation or "Door*",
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
        case Utility() | Entrance() | OtherBuild():
            return formatter.format_generic(
                None if patterns and isinstance(build, Entrance | Utility) else build.category.value,
                size=_opening_size(build)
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


def _opening_size(build: Entrance) -> str:
    width = str(build.door_width) if build.door_width is not None else "?"
    height = str(build.door_height) if build.door_height is not None else "?"
    if build.door_depth and build.door_depth > 1:
        return f"{width}x{height}x{build.door_depth}"
    return f"{width}x{height}"
