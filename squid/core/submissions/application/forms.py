"""Serve the build form and the current choices for its catalogue fields."""

from dataclasses import dataclass, replace
from typing import Protocol

from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.form import ChoiceOption, FormManifest
from squid.core.errors import InvalidStateError
from squid.core.i18n import tr
from squid.core.option_revision import content_revision
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue


class FormManifestRegistry(Protocol):
    """Resolve immutable checked-in form revisions."""

    async def current(self, *, locale: str | None) -> FormManifest: ...

    async def get(self, schema_id: str, revision: int, *, locale: str | None) -> FormManifest | None: ...

    async def edit(self, *, locale: str | None) -> FormManifest: ...


class FormOptionCatalog(Protocol):
    """Resolve approved, revisioned options without coupling the form to persistence."""

    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet: ...


@dataclass(frozen=True, slots=True)
class FormOptionSet:
    """One revision of an approved dynamic option source."""

    source: str
    category: str
    revision: int
    options: tuple[ChoiceOption, ...]

    def __post_init__(self) -> None:
        if self.revision < 1:
            msg = tr(t"submissions-option-revisions-positive = option revisions must be positive")
            raise InvalidStateError(msg)

    @property
    def releases(self) -> ReleaseCatalogue:
        """The Minecraft releases among the choices."""
        return ReleaseCatalogue(MinecraftVersion.parse(option.value) for option in self.options if option.release)

    def for_editions(self, editions: BuildEditions) -> FormOptionSet:
        choices = tuple(option for option in self.options if editions.allows(option.edition))
        return self if choices == self.options else replace(self, options=choices, revision=content_revision(choices))


class SubmissionFormService:
    """Serve form definitions and the current choices for dynamic fields.

    A manifest revision fixes the fields, validation rules, and inline choices.
    Fields with option_source instead name a separately fetched option set,
    such as approved tags. Those choices have their own revision and can change
    without changing the draft's form revision.
    """

    def __init__(self, option_catalog: FormOptionCatalog, manifests: FormManifestRegistry) -> None:
        self._option_catalog = option_catalog
        self._manifests = manifests

    async def manifest(self, *, locale: str | None) -> FormManifest:
        """Return the localized current form with revisioned option-source references."""
        return await self._manifests.current(locale=locale)

    async def manifest_revision(self, schema_id: str, revision: int, *, locale: str | None) -> FormManifest | None:
        """Return one immutable checked-in form revision while this server can validate it."""
        return await self._manifests.get(schema_id, revision, locale=locale)

    async def edit_manifest(self, *, locale: str | None) -> FormManifest:
        """Return the localized current form for editing saved builds; see `build_edit_manifest`."""
        return await self._manifests.edit(locale=locale)

    async def options(self, source: str, category: str, *, locale: str | None) -> FormOptionSet:
        """Resolve one category-aware approved option source."""
        if source in {"community_tags", "measurements"}:
            combined = await self._option_catalog.options("approved_showcase_tags", category, locale=locale)
            options = tuple(
                option for option in combined.options if (option.value_type is None) == (source == "community_tags")
            )
            return FormOptionSet(source, category, content_revision(options), options)
        return await self._option_catalog.options(source, category, locale=locale)
