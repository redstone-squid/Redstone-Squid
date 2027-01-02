"""Read which creator each build credit belongs to.

The rule is the SQL function `credit_creators`, so creator pages, search, build pages and
triggers agree. A mismatch would show different builds than a page counts, or reveal an
identity its owner hid.
"""

from collections.abc import Collection

from sqlalchemy import UUID, Boolean, Integer, SmallInteger, Subquery, Text, column, func, select, union_all
from sqlalchemy.sql.selectable import TableValuedAlias

from squid.core.creators.models import Creator


def credit_creators(build_id: int | None = None) -> TableValuedAlias:
    """Each credit that belongs to a creator, including what only staff and that creator may know."""
    call = func.credit_creators() if build_id is None else func.credit_creators(build_id)
    return call.table_valued(
        column("build_id", Integer),
        column("position", SmallInteger),
        column("creator_id", Integer),
        column("public_id", UUID(as_uuid=True)),
        column("account_id", Integer),
        column("published", Boolean),
        column("name", Text),
        column("role", Text),
    )


def attributed_credits(*, viewers: Collection[int] = ()) -> Subquery:
    """The part of `credit_creators` that anyone may see, plus what belongs to the `viewers` accounts."""
    credits = credit_creators()
    visible = credits.c.published
    if viewers:
        visible |= credits.c.account_id.in_(viewers)
    return select(credits).where(visible).subquery("attributed_credits")


def creator_public_ids() -> Subquery:
    """Every public ID that leads to a creator: its own, and those of creators merged into it.

    Indexing merged IDs keeps links made before a merge finding the surviving creator's builds.

    Columns: `creator_id`, `public_id`.
    """
    own = select(Creator.id.label("creator_id"), Creator.public_id).where(Creator.merged_into_id.is_(None))
    merged = select(Creator.merged_into_id, Creator.public_id).where(Creator.merged_into_id.is_not(None))
    return union_all(own, merged).subquery("creator_public_ids")
