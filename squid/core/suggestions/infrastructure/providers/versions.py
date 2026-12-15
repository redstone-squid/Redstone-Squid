"""Suggestion provider over recognized Minecraft versions."""

from collections.abc import Sequence
from typing import Protocol

from squid.core.suggestions.application import Candidate
from squid.core.suggestions.application.queries import SuggestionRepository
from squid.core.suggestions.application.registry import SuggestionSource
from squid.core.suggestions.domain import SourceKind, SuggestionRequest, ValueType
from squid.core.suggestions.infrastructure.cache import SuggestionCache
from squid.core.versions.domain import VersionEntry


class CanonicalMinecraftVersions(Protocol):
    """Read canonical versions recognized by build persistence."""

    async def list_all(self) -> Sequence[VersionEntry]: ...


class VersionProvider:
    """Suggest cached version names, Java before Bedrock and newest first within each edition."""

    def __init__(self, versions: CanonicalMinecraftVersions, cache: SuggestionCache) -> None:
        self._versions = versions
        self._cache = cache

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        del request
        return await self._cache.get("versions", self._load)

    async def _load(self) -> tuple[Candidate, ...]:
        # Newest first, because an empty query should offer the versions people actually submit
        # against rather than the oldest ones the catalogue happens to start with.
        names = sorted(
            await self._versions.list_all(),
            key=VersionEntry.newest_first_key,
        )
        return tuple(Candidate.create(str(entry), kind="version") for entry in names)


class VersionIdReader(Protocol):
    """Read version database ids with their display names."""

    async def version_ids(self) -> Sequence[tuple[int, str]]: ...


class VersionIdProvider:
    """Suggest versions by name while submitting the database id the command expects."""

    def __init__(self, reader: VersionIdReader, cache: SuggestionCache) -> None:
        self._reader = reader
        self._cache = cache

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        del request
        return await self._cache.get("version-ids", self._load)

    async def _load(self) -> tuple[Candidate, ...]:
        return tuple(
            Candidate.create(str(version_id), label=name, kind="version", terms=(name, str(version_id)))
            for version_id, name in await self._reader.version_ids()
        )


class ConversionVersionReader(Protocol):
    async def conversion_versions(self) -> Sequence[tuple[int, str]]: ...


class ConversionVersionProvider:
    """Offer mapped Java releases while retaining their world-format number."""

    def __init__(self, reader: ConversionVersionReader) -> None:
        self._reader = reader

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        return tuple(
            Candidate.create(name, label=name, kind="version")
            for _number, name in await self._reader.conversion_versions()
        )


def form_version_sources(versions: CanonicalMinecraftVersions, cache: SuggestionCache) -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="approved_source_versions",
            provider=VersionProvider(versions, cache),
            kind=SourceKind.ENUMERABLE,
            kind_label="version",
        ),
    )


def version_sources(repository: SuggestionRepository, cache: SuggestionCache) -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="conversion_versions",
            provider=ConversionVersionProvider(repository),
            kind=SourceKind.ENUMERABLE,
            kind_label="version",
        ),
        SuggestionSource(
            id="version_ids",
            provider=VersionIdProvider(repository, cache),
            kind=SourceKind.ENUMERABLE,
            value_type=ValueType.INTEGER,
            kind_label="version",
        ),
    )
