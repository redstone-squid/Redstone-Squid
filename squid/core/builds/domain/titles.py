"""Catalogue and display title formatting for individual builds."""

import re
from collections.abc import Iterable

from squid.core.builds.models import Build, DoorBuild, EntranceBuild, ExtenderBuild, OtherBuild, UtilityBuild
from squid.core.catalogue.domain import (
    DoorCategory,
    ExtenderCategory,
    FormattedTitle,
    RulesTitleFormatter,
    TitleSection,
    TitleToken,
)
from squid.core.catalogue.domain.titles import CatalogueHeading

from .models import BuildStatus
from .tags import UnresolvedTags

_SHOWCASE_QUALIFIER = re.compile(r"(?:\d+\.\d+\s*s|\d+\s*[Bb]locks)")


def format_build_category(build: Build) -> FormattedTitle:
    """Format the canonical category title without individual-build decoration."""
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
        case DoorBuild():
            return formatter.format_door(
                DoorCategory(
                    wiring_restrictions=(
                        *build.wiring_placement_restrictions,
                        *unresolved.restriction_names("wiring_placement_restrictions"),
                    ),
                    animated_restrictions=(
                        *build.animated_restrictions,
                        *unresolved.restriction_names("animated_restrictions"),
                    ),
                    size=_door_size(build),
                    types=(*build.patterns, *unresolved.patterns),
                    orientation=build.orientation or "Door*",
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
        case ExtenderBuild():
            return formatter.format_extender(
                ExtenderCategory(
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
        case UtilityBuild() | EntranceBuild() | OtherBuild():
            return formatter.format_generic(
                build.category.value,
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


def format_build_heading(build: Build, *, markdown: bool) -> CatalogueHeading:
    """Add moderation status and timing qualifiers to a category title.

    With markdown enabled, unrecognized terms are italicized.
    """
    category = format_build_category(build)
    terms: list[str] = []
    if build.submission_status == BuildStatus.PENDING:
        terms.append("Pending:")
    elif build.submission_status == BuildStatus.REJECTED:
        terms.append("Rejected:")
    if build.ai_generated:
        terms.append("\N{ROBOT FACE}")
    terms.extend(_showcase_qualifiers(build))
    terms.extend(build.component_restrictions)
    terms.extend(_unknown_components(build, markdown=markdown))
    terms.extend(_render_tokens(category.title_tokens, markdown=markdown))
    miscellaneous = (token.value for token in category.subtitle_tokens if token.section is TitleSection.MISCELLANEOUS)
    return CatalogueHeading(title=" ".join(terms), subtitle=" ".join(miscellaneous) or None)


def _door_size(build: DoorBuild) -> str:
    width = str(build.door_width) if build.door_width is not None else "?"
    height = str(build.door_height) if build.door_height is not None else "?"
    if build.door_depth and build.door_depth > 1:
        return f"{width}x{height}x{build.door_depth}"
    return f"{width}x{height}"


def _showcase_qualifiers(build: Build) -> Iterable[str]:
    unresolved = UnresolvedTags.read(build.extra_info)
    return (
        value
        for value in unresolved.restriction_names("miscellaneous_restrictions")
        if _SHOWCASE_QUALIFIER.match(value)
    )


def _unknown_components(build: Build, *, markdown: bool) -> Iterable[str]:
    unresolved = UnresolvedTags.read(build.extra_info)
    return (_italic(value) if markdown else value for value in unresolved.restriction_names("component_restrictions"))


def _render_tokens(tokens: tuple[TitleToken, ...], *, markdown: bool) -> Iterable[str]:
    return (_italic(token.value) if markdown and not token.recognized else token.value for token in tokens)


def _italic(value: str) -> str:
    return f"*{value}*"
