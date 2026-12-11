"""Application ports for Minecraft versions."""

import builtins
from typing import Protocol

from whenever import Instant

from squid.core.builds.application.ports import BuildEditingUnitOfWork
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.versions.domain import Edition, MinecraftVersion, VersionEntry


class VersionRepository(Protocol):
    """Persistence operations required by :class:`VersionService`."""

    async def add(
        self, version: MinecraftVersion, *, released_at: Instant | None = None, breaks_compatibility: bool = False
    ) -> VersionEntry: ...

    async def get(self, version_id: int) -> VersionEntry | None: ...

    async def update(self, entry: VersionEntry) -> VersionEntry | None: ...

    async def delete(self, version_id: int) -> bool: ...

    async def list(self, edition: Edition | None = None) -> builtins.list[VersionEntry]:
        """Return releases in catalogue order, Java first when listing both editions."""
        ...

    async def data_version_for(self, version_label: str) -> int | None: ...

    async def label_for_data_version(self, data_version: int) -> str | None: ...


class VersionUnitOfWork(PermissionUnitOfWork, BuildEditingUnitOfWork, Protocol):
    """Transaction and repositories used by VersionService."""

    @property
    def versions(self) -> VersionRepository: ...
