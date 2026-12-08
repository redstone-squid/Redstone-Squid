from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.versions.domain import MinecraftVersion
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version


async def test_release_snapshot_is_reused_until_a_release_changes(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        release = Version(edition="Java", label="44.0.0", sort_order=4400000)
        session.add(release)
        await session.flush()
        first = await ReleaseSnapshot.load(session)
        assert await ReleaseSnapshot.load(session) is first

        # A correction keeps the row count, so the reload must notice the contents changing.
        await session.execute(update(Version).where(Version.id == release.id).values(label="44.0.1"))
        corrected = await ReleaseSnapshot.load(session)

    assert first.releases[release.id] == MinecraftVersion("Java", 44, 0, 0)
    assert corrected.releases[release.id] == MinecraftVersion("Java", 44, 0, 1)
