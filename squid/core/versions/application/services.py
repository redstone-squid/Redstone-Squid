"""Minecraft version application services."""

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
from squid.core.versions.errors import VersionCatalogUnavailableError, VersionNotFoundError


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
            return await uow.versions.list()

    async def newest(self, edition: Edition) -> str:
        """Return the newest recognized version as a display string.

        Raise VersionCatalogUnavailableError if the edition has no catalog entries.
        """
        versions = await self.list_versions(edition)
        if not versions:
            raise VersionCatalogUnavailableError(edition)
        return str(versions[-1])
