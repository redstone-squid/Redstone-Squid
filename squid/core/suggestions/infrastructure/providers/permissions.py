"""Offer permission nodes, wildcard prefixes, and tag selectors from the code catalogue."""

from functools import cache

from squid.core.i18n import localization_for
from squid.core.permissions.domain.catalogue import CATALOGUE
from squid.core.suggestions.application import Candidate
from squid.core.suggestions.application.registry import SuggestionSource
from squid.core.suggestions.domain import SourceKind
from squid.core.suggestions.infrastructure.providers.static import CallableProvider, StaticProvider
from squid_i18n import Localization, resolve_text

WILDCARD = "**"


@cache
def permission_node_candidates(localization: Localization) -> tuple[Candidate, ...]:
    """Suggest concrete permission nodes."""
    return tuple(
        Candidate.create(
            node.name,
            label=resolve_text(node.description, localization).plain(),
            description=node.name,
            kind="permission_node",
        )
        for node in CATALOGUE.values()
    )


def permission_pattern_candidates() -> tuple[Candidate, ...]:
    """Suggest anything a grant may be written against: nodes, wildcards, and tag selectors."""
    patterns: dict[str, str] = {WILDCARD: "every permission"}
    for node in CATALOGUE.values():
        patterns[node.name] = node.scope.value
        segments = node.name.split(".")
        for depth in range(1, len(segments)):
            prefix = ".".join(segments[:depth])
            patterns.setdefault(f"{prefix}.{WILDCARD}", f"every {prefix} permission")
        for tag in node.tags:
            patterns.setdefault(f"@{tag.value}", f"every permission tagged {tag.value}")
    return tuple(
        Candidate.create(pattern, description=description, kind="permission_pattern")
        for pattern, description in sorted(patterns.items())
    )


@cache
def permission_sources() -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="permission_nodes",
            provider=CallableProvider(lambda request: permission_node_candidates(localization_for(request.locale))),
            kind=SourceKind.ENUMERABLE,
            kind_label="permission_node",
        ),
        SuggestionSource(
            id="permission_patterns",
            provider=StaticProvider(permission_pattern_candidates()),
            kind=SourceKind.ENUMERABLE,
            kind_label="permission_pattern",
        ),
    )
