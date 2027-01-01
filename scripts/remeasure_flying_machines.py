"""Correct the tags and piston count of every flying machine from its saved schematic analysis.

Run this once after a release adds something that the blocks decide, when its official tags are synced.
Each machine is one transaction, and repeating a run changes nothing.
"""

import asyncio

from sqlalchemy import func, select

import squid.core.persistence.model_registry  # noqa: F401 - loads every mapped table
from squid.config import load_database_config
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.infrastructure.measured_tags import MeasuredTags
from squid.core.builds.models import Build, FlyingMachine
from squid.core.persistence.engine import DatabaseEngine
from squid.core.tags.models import OfficialTagSync
from squid.core.tags.official import OFFICIAL_TAGS


async def main() -> None:
    database = DatabaseEngine(load_database_config(), application_name="squid-remeasure-flying-machines")
    try:
        async with database.async_session() as session:
            latest = select(OfficialTagSync.revision).order_by(OfficialTagSync.created_at.desc()).limit(1)
            if await session.scalar(latest) != OFFICIAL_TAGS.revision:
                msg = "The official tags of this release are not synced."
                raise SystemExit(msg)
            machines = select(Build.id).where(Build.category == BuildKind.FLYING_MACHINE).order_by(Build.id)
            ids = (await session.scalars(machines)).all()
        for build_id in ids:
            async with database.async_session() as session:
                await MeasuredTags(session).refresh_reanalyzed([build_id])
                await session.commit()
        async with database.async_session() as session:
            counted = await session.scalar(select(func.count(FlyingMachine.piston_count)))
        print(f"Checked {len(ids)} flying machines. {counted} have a piston count.")
    finally:
        await database.close()


if __name__ == "__main__":
    asyncio.run(main())
