"""Store record category identities as rows of `record_categories`."""

from collections.abc import Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain.models import BuildKind
from squid.core.errors import DataIntegrityError
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.timeline_models import RecordCategory
from squid.core.tags.models import TagDefinition

_MATCHING_IDS = text("""
    SELECT w.position, c.id
    FROM jsonb_to_recordset(:wanted) AS w(
        position integer, edition text, door_size text, extender_length integer, orientation text,
        pattern_ids bigint[], pattern_names text[], restriction_ids bigint[], restriction_values jsonb
    )
    JOIN record_categories c USING (
        edition, orientation, pattern_ids, pattern_names, restriction_ids, restriction_values
    )
    WHERE c.build_kind = :kind
        AND coalesce(c.door_size, '') = coalesce(w.door_size, '')
        AND coalesce(c.extender_length, -1) = coalesce(w.extender_length, -1)
""").bindparams(bindparam("wanted", type_=JSONB))


async def category_ids(
    session: AsyncSession, kind: BuildKind, identities: Iterable[CategoryIdentity], *, create: bool = True
) -> dict[CategoryIdentity, int]:
    """Return the row ID of each of `identities`, all of build `kind`.

    With `create`, missing categories are inserted; otherwise they are left out of the result.
    """
    wanted = set(identities)
    if not wanted:
        return {}
    ordered = list(wanted)
    # Match in the database, because a kind can have around 100,000 categories and a batch can name
    # them all. The coalesced columns are nullable, and "is not distinct from" can't use a hash join.
    rows = await session.execute(
        _MATCHING_IDS,
        {
            "kind": kind.value,
            "wanted": [RecordCategory.values(each) | {"position": position} for position, each in enumerate(ordered)],
        },
    )
    found = {ordered[position]: id_ for position, id_ in rows}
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
