"""Tags and the piston count that a build's schematic decides, for the kinds of build that must have one."""

from typing import cast

from sqlalchemy import Table, delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain.models import SCHEMATIC_REQUIRED
from squid.core.builds.history import BuildEditContext
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.models import Build, FlyingMachine
from squid.core.schematics.domain.components import ComponentEvidence
from squid.core.schematics.models import BuildSchematic
from squid.core.tags.domain import TagAuthority
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS


class MeasuredTags:
    """Keep a build's tags in step with its primary schematic.

    A tag the blocks support is added and one they contradict is removed. One they cannot decide
    stays as people chose it. Other kinds of build only get suggestions.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def refresh(self, build_id: int) -> None:
        """Correct the tags and piston count within the caller's edit scope."""
        session = self._session
        row = (
            await session.execute(
                select(
                    Build.category, BuildSchematic.block_counts, BuildSchematic.block_count, BuildSchematic.entity_count
                )
                .join(BuildSchematic, BuildSchematic.build_id == Build.id)
                .where(Build.id == build_id, Build.category.in_(SCHEMATIC_REQUIRED), BuildSchematic.is_primary)
            )
        ).one_or_none()
        if row is None:
            return
        kind, block_counts, block_count, entity_count = row
        evidence = ComponentEvidence.measure(block_counts, block_count, entity_count, kind)
        machines = cast(Table, FlyingMachine.__table__)
        await session.execute(
            update(machines)
            .where(machines.c.build_id == build_id, machines.c.piston_count.is_distinct_from(evidence.pistons))
            .values(piston_count=evidence.pistons)
        )
        measured = [tag.key for tag in OFFICIAL_TAGS if tag.blocks is not None and kind in tag.applies_to]
        definitions = {
            definition.stable_key: definition
            for definition in await session.scalars(
                select(TagDefinition).where(
                    TagDefinition.authority == TagAuthority.OFFICIAL, TagDefinition.stable_key.in_(measured)
                )
            )
        }
        assigned = TagAssignment.build_id == build_id
        ids = {key: definition.id for key, definition in definitions.items()}
        await session.execute(
            delete(TagAssignment).where(
                assigned, TagAssignment.tag_id.in_([ids[key] for key in evidence.conflicts if key in ids])
            )
        )
        undecided = ids.keys() - evidence.conflicts.keys() - set(evidence.supported)
        await session.execute(
            update(TagAssignment)
            .where(
                assigned, TagAssignment.tag_id.in_([ids[key] for key in undecided]), TagAssignment.origin == "measured"
            )
            .values(origin="submitted")
        )
        for key in evidence.supported:
            if (definition := definitions.get(key)) is None:
                continue
            await session.execute(
                insert(TagAssignment)
                .values(
                    build_id=build_id,
                    tag_id=definition.id,
                    value_type=definition.value_type,
                    definition_revision=definition.revision,
                    origin="measured",
                )
                .on_conflict_do_update(
                    index_elements=[TagAssignment.build_id, TagAssignment.tag_id],
                    set_={"origin": "measured"},
                    where=TagAssignment.origin != "measured",
                )
            )

    async def refresh_reanalyzed(self, build_ids: list[int]) -> None:
        """Correct the tags of builds whose schematic was analyzed again, as an edit of its own."""
        kinds = Build.id.in_(build_ids) & Build.category.in_(SCHEMATIC_REQUIRED)
        measured = (await self._session.scalars(select(Build.id).where(kinds).order_by(Build.id))).all()
        if not measured:
            return
        context = BuildEditContext.from_actor("schematic_worker", source="schematic_reanalysis", operation="schematic")
        async with build_edit_scope(self._session, context):
            for build_id in measured:
                await self.refresh(build_id)
