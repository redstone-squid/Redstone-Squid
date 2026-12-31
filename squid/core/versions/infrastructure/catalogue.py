"""Share one copy of the release catalogue per process, reloaded when the versions table changes."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue
from squid.core.versions.models import Version

# Hashes the catalogue's contents rather than tracking writes, so a copy can never be stale and
# every process (and every test database) stays correct without an invalidation channel.
_FINGERPRINT = text("""
    SELECT md5(coalesce(string_agg(
        concat_ws(',', id, edition, label, release_kind, sort_order, breaks_compatibility), ';' ORDER BY id
    ), ''))
    FROM versions
""")


@dataclass(frozen=True, slots=True)
class ReleaseSnapshot:
    """Every catalogued release by version ID, and the catalogue they form."""

    releases: Mapping[int, MinecraftVersion]
    catalogue: ReleaseCatalogue

    _latest: ClassVar[tuple[str, ReleaseSnapshot] | None] = None

    @classmethod
    async def load(cls, session: AsyncSession) -> ReleaseSnapshot:
        """Return the releases `session` sees, reusing this process's copy when they are unchanged.

        Checking costs one single-value query; rebuilding loads every release, which record
        pages would otherwise do several times per request.
        """
        fingerprint = await session.scalar(_FINGERPRINT)
        assert fingerprint is not None
        if cls._latest is not None and cls._latest[0] == fingerprint:
            return cls._latest[1]
        releases = {version.id: version.release for version in await session.scalars(select(Version))}
        snapshot = ReleaseSnapshot(releases, ReleaseCatalogue(releases.values()))
        cls._latest = fingerprint, snapshot
        return snapshot
