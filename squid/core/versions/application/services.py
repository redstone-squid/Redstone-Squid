"""Minecraft version application services."""

import re
from contextlib import AbstractAsyncContextManager
from dataclasses import replace

from whenever import Instant

from squid.core.actors import Actor, WorkerActor
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import VERSION_ENTRY_CREATE, VERSION_ENTRY_DELETE, VERSION_ENTRY_EDIT
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.application.ports import VersionUnitOfWork
from squid.core.versions.domain import (
    Edition,
    MinecraftVersion,
    VersionCorrection,
    VersionEntry,
)
from squid.core.versions.errors import InvalidVersionError, VersionCatalogUnavailableError, VersionNotFoundError


class VersionService:
    """Parse, store, and list recognized Minecraft versions."""

    def __init__(self, *, uow_factory: UnitOfWorkFactory[VersionUnitOfWork], actor: Actor) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self._permissions = PermissionService(uow_factory=uow_factory)

    async def add(
        self,
        version_string: str,
        *,
        edition: Edition | None = None,
        released_at: Instant | None = None,
        breaks_compatibility: bool = False,
        sort_order: int | None = None,
    ) -> VersionEntry:
        """Parse and store a version, using `edition` to override the parsed edition.

        Raises VersionExistsError when the catalogue already has the release.
        """
        version = replace(MinecraftVersion.parse(version_string, edition), position=sort_order)
        async with self._uow_factory() as uow:
            if not (isinstance(self._actor, WorkerActor) and self._actor.worker_name == "discord.version-announcement"):
                await self._permissions.require(self._actor, VERSION_ENTRY_CREATE, uow=uow)
            stored = await uow.versions.add(version, released_at=released_at, breaks_compatibility=breaks_compatibility)
            await uow.commit()
            return stored

    async def correct(self, version_id: int, correction: VersionCorrection) -> VersionEntry:
        """Fix a mistaken entry in place. Builds and records that use it show the corrected release.

        Raises VersionNotFoundError for an unknown ID, InvalidVersionError for a
        negative release number, and VersionExistsError when the result duplicates
        another entry.
        """
        async with self._uow_factory() as uow, self._editing_builds(uow, self._actor, "version_correction"):
            await self._permissions.require(self._actor, VERSION_ENTRY_EDIT, uow=uow)
            entry = await uow.versions.get(version_id)
            if entry is None:
                raise VersionNotFoundError(version_id)
            stored = await uow.versions.update(correction.apply(entry))
            if stored is None:
                raise VersionNotFoundError(version_id)
            await uow.commit()
            return stored

    async def delete(self, version_id: int) -> None:
        """Delete an entry nothing uses yet, such as one added by mistake.

        Raises VersionNotFoundError for an unknown ID and VersionInUseError when
        builds or records refer to it; correct those entries instead.
        """
        async with self._uow_factory() as uow, self._editing_builds(uow, self._actor, "version_delete"):
            await self._permissions.require(self._actor, VERSION_ENTRY_DELETE, uow=uow)
            if not await uow.versions.delete(version_id):
                raise VersionNotFoundError(version_id)
            await uow.commit()

    @staticmethod
    def _editing_builds(uow: VersionUnitOfWork, actor: Actor, source: str) -> AbstractAsyncContextManager[None]:
        # A build's history snapshot includes its version labels, so PostgreSQL records
        # changes to a version that builds use as edits of those builds.
        return uow.builds.editing(
            actor=actor.linked_account_id if actor.linked_account_id is not None else actor.reference, source=source
        )

    async def data_version_for(self, version_label: str) -> int | None:
        """Return the saved-data version, or None for an invalid, unknown, or unmapped release."""
        async with self._uow_factory() as uow:
            return await uow.versions.data_version_for(version_label)

    async def label_for_data_version(self, data_version: int) -> str | None:
        """Return the earliest matching catalogue release, or None if no release matches."""
        async with self._uow_factory() as uow:
            return await uow.versions.label_for_data_version(data_version)

    async def list_versions(self, edition: Edition) -> list[VersionEntry]:
        """Return catalog versions for one edition, from oldest to newest."""
        async with self._uow_factory() as uow:
            return await uow.versions.list(edition)

    async def list_all(self) -> list[VersionEntry]:
        """List Java versions followed by Bedrock versions, oldest first within each edition."""
        async with self._uow_factory() as uow:
            java = await uow.versions.list("Java")
            bedrock = await uow.versions.list("Bedrock")
            return [*java, *bedrock]

    async def list_display(self, edition: Edition, *, limit: int | None = None) -> list[str]:
        """Return oldest-first display strings, optionally sliced to `limit`."""
        versions = await self.list_versions(edition)
        return [str(version) for version in (versions if limit is None else versions[:limit])]

    async def newest(self, edition: Edition) -> str:
        """Return the newest recognized version as a display string.

        Raise VersionCatalogUnavailableError if the edition has no catalog entries.
        """
        versions = await self.list_versions(edition)
        if not versions:
            raise VersionCatalogUnavailableError(edition)
        return str(versions[-1])

    async def resolve_spec(self, version_spec: str) -> list[str]:
        """Resolve comma-separated version selections against the catalog.

        `1.19` selects every known patch in that release. `1.19 - 1.20` includes
        both endpoints and every known patch of 1.20. Tildes and typographic dashes
        between numeric bounds are also accepted. `1.21+` selects 1.21.0 and
        later releases. A full version such as `1.21.4` selects only that entry.
        Prefix a selection with `!` to exclude it: `1.8+, !1.16+` stops before 1.16.
        Exclusions apply to every positive selection, regardless of their order.
        Exclusions alone do not claim compatibility with any release.

        Prefix the selection with `Java` or `Bedrock`; Java is the default.
        Unlike parse_version_string, these edition names are case-sensitive.
        Results follow selection order and catalog order within each selection.
        Overlapping selections can produce duplicates; unknown versions contribute
        no entries. An edition alone selects no particular release. Malformed
        version numbers raise InvalidVersionError.
        """
        edition = self._edition_from_spec(version_spec)
        normalized_spec = version_spec.replace("Java", "").replace("Bedrock", "").strip()
        if not normalized_spec and version_spec.strip() in {"Java", "Bedrock"}:
            return []
        normalized_spec = re.sub(r"(?<=\d)\s*[~\uff5e\u2013\u2014]\s*(?=\d)", " - ", normalized_spec)
        versions = await self.list_versions(edition)
        available = [
            (entry.version.major, entry.version.minor, entry.version.patch)
            for entry in versions
            if entry.version.release_kind == "release"
        ]
        resolved: list[str] = []
        excluded: list[str] = []

        beta = {entry.version.number.casefold(): entry.version for entry in versions if entry.version.label}
        for part in (part.strip() for part in normalized_spec.split(",")):
            destination = excluded if part.startswith("!") else resolved
            part = part.removeprefix("!").strip()
            if part.casefold().startswith("beta "):
                bounds = re.split(r"\s*[-~\u2013\u2014\uff5e]\s*", part.removesuffix("+"))
                first = beta.get(bounds[0].strip().casefold())
                last = beta.get(bounds[-1].strip().casefold())
                if len(bounds) > 2:
                    msg = "Invalid Beta release range."
                    raise InvalidVersionError(msg)
                if first and last:
                    destination.extend(
                        str(v)
                        for v in beta.values()
                        if first.sort_key <= v.sort_key and (part.endswith("+") or v.sort_key <= last.sort_key)
                    )
                continue
            if "-" in part:
                start_text, end_text = self._range_bounds(part)
                start = self._parse_range_start(start_text)
                end = self._parse_range_end(end_text, available)
                destination.extend(f"{edition} {a}.{b}.{c}" for a, b, c in available if start <= (a, b, c) <= end)
            elif part.endswith("+"):
                start = self._parse_range_start(part[:-1].strip())
                destination.extend(f"{edition} {a}.{b}.{c}" for a, b, c in available if (a, b, c) >= start)
            else:
                numbers = self._parse_version_numbers(part)
                if len(numbers) == 2:
                    destination.extend(f"{edition} {a}.{b}.{c}" for a, b, c in available if (a, b) == numbers)
                elif numbers in available:
                    destination.append(f"{edition} {numbers[0]}.{numbers[1]}.{numbers[2]}")

        exclusions = set(excluded)
        return [name for name in resolved if name not in exclusions]

    @staticmethod
    def _edition_from_spec(version_spec: str) -> Edition:
        has_bedrock = "Bedrock" in version_spec
        has_java = "Java" in version_spec
        if has_bedrock and has_java:
            msg = "Cannot specify both Java and Bedrock in the version spec."
            raise InvalidVersionError(msg, context={"version_spec": version_spec})
        return "Bedrock" if has_bedrock else "Java"

    @staticmethod
    def _range_bounds(part: str) -> tuple[str, str]:
        bounds = tuple(bound.strip() for bound in part.split("-"))
        if len(bounds) != 2:
            msg = f"Invalid version range format in {part}, expected exactly 2 parts, got {len(bounds)}."
            raise InvalidVersionError(msg, context={"range": part})
        return bounds

    @staticmethod
    def _parse_version_numbers(value: str) -> tuple[int, int] | tuple[int, int, int]:
        msg = f"Invalid version number: {value!r}."
        try:
            numbers = tuple(map(int, value.split(".")))
        except ValueError as exc:
            raise InvalidVersionError(msg, context={"version": value}) from exc
        if len(numbers) == 2 or len(numbers) == 3:
            return numbers
        raise InvalidVersionError(msg, context={"version": value})

    @classmethod
    def _parse_range_start(cls, value: str) -> tuple[int, int, int]:
        numbers = cls._parse_version_numbers(value)
        if len(numbers) == 2:
            return numbers[0], numbers[1], 0
        return numbers

    @classmethod
    def _parse_range_end(
        cls,
        value: str,
        available: list[tuple[int, int, int]],
    ) -> tuple[int, int, int]:
        numbers = cls._parse_version_numbers(value)
        if len(numbers) == 3:
            return numbers
        major, minor = numbers
        patches = [
            patch
            for candidate_major, candidate_minor, patch in available
            if (candidate_major, candidate_minor) == numbers
        ]
        return major, minor, max(patches, default=0)
