"""Approved, authoritative submission form options."""

from collections.abc import Sequence
from typing import Protocol, override

from squid.core.builds.form import ChoiceOption
from squid.core.option_revision import content_revision
from squid.core.submissions.application import FormOptionCatalog, FormOptionSet
from squid.core.tags.domain import TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from squid.core.versions.domain import VersionEntry

_SOURCES = {
    "approved_restrictions": TagSemanticKind.RESTRICTION,
    "approved_patterns": TagSemanticKind.PATTERN,
    "approved_showcase_tags": TagSemanticKind.SHOWCASE,
}


class ApprovedTagDefinitions(Protocol):
    """Read the tag definitions approved for public clients."""

    async def public_definitions(self) -> Sequence[TagDefinition]: ...


class CanonicalMinecraftVersions(Protocol):
    """Read canonical versions recognized by build persistence."""

    async def list_all(self) -> Sequence[VersionEntry]: ...


class ApprovedSubmissionOptionCatalog(FormOptionCatalog):
    """Project approved tags and canonical versions into choices any client can draw."""

    def __init__(self, tags: ApprovedTagDefinitions, versions: CanonicalMinecraftVersions) -> None:
        self._tags = tags
        self._versions = versions

    @override
    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        """Return approved options and a revision derived from their values and labels.

        This adapter does not filter by category or localize labels. Versions are
        newest first within each edition, with Java before Bedrock; tags use label
        order. Unknown sources raise ValueError.
        """
        del locale
        if source == "approved_source_versions":
            choices = tuple(
                ChoiceOption.for_release(value.version, rank)
                for rank, value in enumerate(
                    sorted(
                        await self._versions.list_all(),
                        key=VersionEntry.newest_first_key,
                    )
                )
            )
            return FormOptionSet(source, category, content_revision(choices), choices)
        try:
            semantic_kind = _SOURCES[source]
        except KeyError as error:
            msg = f"unknown submission option source: {source}"
            raise ValueError(msg) from error
        definitions = tuple(
            definition
            for definition in await self._tags.public_definitions()
            if definition.semantic_kind is semantic_kind
        )
        choices = tuple(
            ChoiceOption(
                definition.stable_key,
                definition.display_name,
                None if definition.value_type is TagValueType.NONE else definition.value_type.value,
                definition.edition,
                restriction_type=definition.restriction_type,
                applies_to=tuple(kind.value.lower() for kind in definition.applies_to),
                description=definition.description if semantic_kind == TagSemanticKind.SHOWCASE else None,
                build_count=definition.build_count if semantic_kind == TagSemanticKind.SHOWCASE else None,
            )
            for definition in sorted(definitions, key=lambda item: (item.display_name.casefold(), item.stable_key))
        )
        return FormOptionSet(source, category, content_revision(choices), choices)
