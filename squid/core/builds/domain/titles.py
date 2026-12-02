"""Catalogue and display title formatting for individual builds."""

import re

from squid.core.builds.domain.expansion import TILEABLE_TAGS
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.expansion_titles import OpeningTitle
from squid.core.builds.models import Build, Door, Entrance, Extender, OtherBuild, Utility
from squid.core.catalogue.domain import (
    DoorCategory,
    ExtenderCategory,
    FormattedTitle,
    RulesTitleFormatter,
    TitleTag,
)
from squid.core.catalogue.domain.titles import EXPANSION_TERMS, OPENING_FORMULAS_NOTE

from .tags import UnresolvedTags

_SHOWCASE_QUALIFIER = re.compile(r"(?:\d+\.\d+\s*s|\d+\s*[Bb]locks)")


def format_build_category(build: Build) -> FormattedTitle:
    """Format the canonical category title without individual-build decoration."""
    tags = tuple(
        TitleTag(
            definition.restriction_type or str(definition.semantic_kind),
            definition.display_name,
            definition.id,
            definition.title_rank,
            tuple(sorted((row.locale, row.label) for row in definition.translations)),
        )
        for definition in (tag.definition for tag in build.tags)
    )
    formatter = RulesTitleFormatter()
    unresolved = UnresolvedTags.read(build.extra_info)
    components = (*build.component_restrictions, *unresolved.restriction_names("component_restrictions"))
    miscellaneous = (
        *build.miscellaneous_restrictions,
        *(
            value
            for value in unresolved.restriction_names("miscellaneous_restrictions")
            if not _SHOWCASE_QUALIFIER.match(value)
        ),
    )
    match build:
        case Door():
            wiring = (
                *build.wiring_placement_restrictions,
                *unresolved.restriction_names("wiring_placement_restrictions"),
            )
            keys = {"_".join(value.casefold().replace("-", " ").split()) for value in wiring}
            expansion = next((term for term in EXPANSION_TERMS if term.casefold().replace(" ", "_") in keys), None)
            if build.parameterization is not None and not keys & TILEABLE_TAGS and expansion in (None, "Expandable"):
                expansion = (
                    "Infinitely Expandable"
                    if NormalizedExpansion.from_source(build.parameterization).proves_unbounded_opening()
                    else "Expandable"
                )
            opening = (
                OpeningTitle.from_expansion(
                    (build.door_width, build.door_height, build.door_depth), build.parameterization
                )
                if expansion
                else OpeningTitle(_door_size(build))
            )
            return formatter.format_door(
                DoorCategory(
                    tags=tags,
                    wiring_restrictions=wiring,
                    animated_restrictions=(
                        *build.animated_restrictions,
                        *unresolved.restriction_names("animated_restrictions"),
                    ),
                    size=opening.size,
                    expansion=expansion,
                    expansion_note=(
                        OPENING_FORMULAS_NOTE
                        if opening.has_formula_details
                        else f"{opening.even_parameter} even"
                        if opening.even_parameter
                        else None
                    ),
                    types=(*build.patterns, *unresolved.patterns),
                    orientation=build.orientation or "Door*",
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
        case Extender():
            return formatter.format_extender(
                ExtenderCategory(
                    tags=tags,
                    wiring_restrictions=(
                        *build.wiring_placement_restrictions,
                        *unresolved.restriction_names("wiring_placement_restrictions"),
                    ),
                    orientation=build.orientation or "Unknown direction",
                    length=build.extension_length,
                    types=(
                        *(build.patterns or ([build.extender_type] if build.extender_type else [])),
                        *unresolved.patterns,
                    ),
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
        case Utility() | Entrance() | OtherBuild():
            return formatter.format_generic(
                build.category.value,
                tags=tags,
                wiring=(
                    *build.wiring_placement_restrictions,
                    *unresolved.restriction_names("wiring_placement_restrictions"),
                ),
                animated=(*build.animated_restrictions, *unresolved.restriction_names("animated_restrictions")),
                patterns=(*build.patterns, *unresolved.patterns),
                components=components,
                miscellaneous=miscellaneous,
            )
        case _:
            msg = f"Title grammar does not support {build.category or 'uncategorized builds'}."
            raise NotImplementedError(msg)


def _door_size(build: Door) -> str:
    width = str(build.door_width) if build.door_width is not None else "?"
    height = str(build.door_height) if build.door_height is not None else "?"
    if build.door_depth and build.door_depth > 1:
        return f"{width}x{height}x{build.door_depth}"
    return f"{width}x{height}"
