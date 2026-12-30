"""Store record category identities as rows of `record_categories`."""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain.models import BuildKind
from squid.core.errors import DataIntegrityError
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.timeline_models import RecordCategory
from squid.core.tags.models import TagDefinition


async def category_ids(
    session: AsyncSession, kind: BuildKind, identities: Iterable[CategoryIdentity], *, create: bool = True
) -> dict[CategoryIdentity, int]:
    """Return the row ID of each of `identities`, all of build `kind`.

    With `create`, missing categories are inserted; otherwise they are left out of the result.
    """
    wanted = set(identities)
    if not wanted:
        return {}
    # A kind has some thousands of categories, so reading them all beats matching nine columns per identity.
    rows = await session.execute(select(RecordCategory).where(RecordCategory.build_kind == kind))
    found = {category.identity: category.id for category in rows.scalars()}
    missing = sorted(wanted - found.keys())
    if missing and create:
        trapdoor = await session.scalar(TagDefinition.trapdoor_id())
        inserted = await session.scalars(
            insert(RecordCategory)
            .on_conflict_do_nothing(constraint="record_categories_identity")
            .returning(RecordCategory),
            [RecordCategory.values(each) | {"trapdoor": trapdoor in each.restriction_ids} for each in missing],
        )
        found.update((category.identity, category.id) for category in inserted)
        if lost := wanted - found.keys():
            # Another transaction inserted these after our snapshot; a retry will see them.
            msg = "A record category was created concurrently."
            raise DataIntegrityError(msg, context={"categories": [repr(identity) for identity in sorted(lost)]})
    return {identity: found[identity] for identity in wanted if identity in found}
