"""Store record category identities as rows of `record_categories`."""

from collections.abc import Iterable

from sqlalchemy import Text, any_, literal, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain.models import BuildKind
from squid.core.errors import DataIntegrityError
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, PatternShape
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
    # Reading every category of the wanted door sizes beats matching nine columns per identity. Doors have
    # around 100,000 categories, so read plain columns: loading objects takes several times longer.
    sizes = list({each.shape.size for each in wanted if isinstance(each.shape, DoorShape | PatternShape)})
    rows = await session.execute(
        select(RecordCategory.__table__).where(
            RecordCategory.build_kind == kind,
            or_(RecordCategory.door_size.is_(None), RecordCategory.door_size == any_(literal(sizes, ARRAY(Text)))),
        )
    )
    found = {RecordCategory.identity_from(row): row.id for row in rows}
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
