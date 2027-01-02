"""Find the records whose categories differ from one record's in a single part."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum

from sqlalchemy import ColumnElement, and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from squid.core.builds.domain import DOOR_ORIENTATIONS, EXTENDER_DIRECTIONS
from squid.core.catalogue.domain.titles import TitleSection, TitleToken
from squid.core.records.application.read_models import RecordVariant, RecordVariants
from squid.core.records.domain import RecordCriterion
from squid.core.records.infrastructure.reads import criterion_tabs, current_rows
from squid.core.records.timeline_models import Record, RecordCategory, TimelineCurrent
from squid.core.schematics.domain.flight import Flight
from squid.core.tags.domain import TagModerationStatus
from squid.core.tags.models import TagDefinition, TagImplication

_ORIENTATIONS = tuple(dict.fromkeys((*DOOR_ORIENTATIONS, *EXTENDER_DIRECTIONS, *Flight)))


class _Part(Enum):
    """The category columns that one control changes.

    The door type control changes a trapdoor's restriction, so restrictions compare without it.
    """

    SIZE = ("door_size", "extender_length")
    ORIENTATION = ("orientation", "trapdoor")
    PATTERN = ("pattern_ids", "pattern_names")
    RESTRICTION = ("restriction_ids", "restriction_values")

    def of(self, category: RecordCategory, trapdoor_id: int | None) -> list[object]:
        if self is _Part.RESTRICTION:
            return [set(category.restriction_ids) - {trapdoor_id}, category.restriction_values]
        return [getattr(category, column) for column in self.value]

    def matches(self, category: RecordCategory, trapdoor_id: int | None) -> ColumnElement[bool]:
        """Whether a row has the same part as `category`."""
        if self is _Part.RESTRICTION:
            others = [tag_id for tag_id in category.restriction_ids if tag_id != trapdoor_id]
            return and_(
                func.array_remove(RecordCategory.restriction_ids, trapdoor_id)
                == literal(others, RecordCategory.restriction_ids.type),
                RecordCategory.restriction_values == category.restriction_values,
            )
        return and_(
            *(getattr(RecordCategory, column).is_not_distinct_from(getattr(category, column)) for column in self.value)
        )


@dataclass(frozen=True, slots=True)
class _RestrictionToggle:
    tag: TagDefinition
    restriction_ids: list[int]
    """The category's restrictions after the toggle."""
    selected: bool = False
    replaces: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Found:
    category: RecordCategory
    record_id: int


async def record_variants(session: AsyncSession, record_id: int, scope: frozenset[int] | None) -> RecordVariants | None:
    """Return the records one change away from a record in `scope`, or None for an unknown record."""
    record = await session.scalar(select(Record).where(Record.id == record_id).options(joinedload(Record.category)))
    if record is None:
        return None
    origin = record.category
    trapdoor_id = await session.scalar(TagDefinition.trapdoor_id())
    toggles = await _restriction_toggles(session, origin, trapdoor_id)
    found = await _one_change_away(session, record, toggles, scope, trapdoor_id)
    tabs = {tab.record_id: tab for tab in await criterion_tabs(session, [each.record_id for each in found])}
    patterns = await _tags(session, {tag_id for each in found for tag_id in each.category.pattern_ids})

    def changing(part: _Part) -> list[_Found]:
        """The current category and those that differ from it in `part`."""
        return [
            each
            for each in found
            if all(
                other.of(each.category, trapdoor_id) == other.of(origin, trapdoor_id)
                for other in _Part
                if other is not part
            )
        ]

    def variant(each: _Found, value: str, name: str) -> RecordVariant:
        return RecordVariant(value, name, tabs.get(each.record_id), selected=each.category.id == origin.id)

    def pattern(each: _Found) -> RecordVariant:
        tags = [patterns[tag_id] for tag_id in each.category.pattern_ids if tag_id in patterns]
        return variant(
            each,
            "+".join((*(tag.slug for tag in tags), *each.category.pattern_names)),
            ", ".join((*(tag.label for tag in tags), *each.category.pattern_names)),
        )

    by_restrictions = {
        tuple(each.category.restriction_ids): tabs.get(each.record_id) for each in changing(_Part.RESTRICTION)
    }
    return RecordVariants(
        sizes=tuple(
            variant(each, size, size)
            for each in sorted(changing(_Part.SIZE), key=lambda each: each.category.catalogue_order)
            if (size := each.category.door_size or str(each.category.extender_length or ""))
        ),
        orientations=tuple(
            variant(each, orientation, TitleToken(orientation, TitleSection.ORIENTATION).label())
            for orientation in _ORIENTATIONS
            for each in changing(_Part.ORIENTATION)
            if each.category.door_type == orientation
        ),
        patterns=tuple(
            sorted(map(pattern, changing(_Part.PATTERN)), key=lambda each: (each.value.count("+"), each.name))
        ),
        restrictions=tuple(
            RecordVariant(
                toggle.tag.slug,
                toggle.tag.label,
                by_restrictions.get(tuple(toggle.restriction_ids)),
                selected=toggle.selected,
                replaces=toggle.replaces,
            )
            for toggle in toggles
        ),
    )


async def _one_change_away(
    session: AsyncSession,
    record: Record,
    toggles: Sequence[_RestrictionToggle],
    scope: frozenset[int] | None,
    trapdoor_id: int | None,
) -> list[_Found]:
    """The record's own category and each one in `scope` that differs in one part, with the record to open there.

    Restrictions differ only as `toggles` say. A category without the record's criterion opens at another.
    """
    origin = record.category
    same = {part: part.matches(origin, trapdoor_id) for part in _Part}
    toggled = and_(
        *(condition for part, condition in same.items() if part is not _Part.RESTRICTION),
        RecordCategory.restriction_ids.in_([toggle.restriction_ids for toggle in toggles]),
    )
    rows = await session.execute(
        current_rows(scope)
        .where(
            RecordCategory.build_kind == origin.build_kind,
            RecordCategory.edition == origin.edition,
            RecordCategory.id != origin.id,
            or_(
                *(
                    and_(*(condition for part, condition in same.items() if part is not changed))
                    for changed in (_Part.SIZE, _Part.ORIENTATION, _Part.PATTERN)
                ),
                toggled,
            ),
        )
        .with_only_columns(TimelineCurrent.record_id, TimelineCurrent.criterion, RecordCategory)
    )
    categories: dict[int, RecordCategory] = {}
    records: defaultdict[int, dict[RecordCriterion, int]] = defaultdict(dict)
    for record_id, criterion, category in rows:
        # A toggle keeps the limits of the restrictions that stay, and never adds one.
        if any(value not in origin.restriction_values for value in category.restriction_values):
            continue
        categories[category.id] = category
        records[category.id][RecordCriterion(criterion)] = record_id
    wanted = RecordCriterion(record.criterion)
    return [
        _Found(origin, record.id),
        *(
            _Found(category, records[id_][wanted if wanted in records[id_] else RecordCriterion.default(records[id_])])
            for id_, category in categories.items()
        ),
    ]


async def _restriction_toggles(
    session: AsyncSession, origin: RecordCategory, trapdoor_id: int | None
) -> list[_RestrictionToggle]:
    """Toggle each restriction besides trapdoor used by categories of the same kind and edition, in name order.

    Choosing a restriction replaces those it implies or that imply it, as no category has both, and
    other tiers of the same family, such as Finitely for Infinitely Expandable.
    Restrictions with a limit can only be removed.
    """
    current = set(origin.restriction_ids)
    known = await session.scalars(
        select(func.unnest(RecordCategory.restriction_ids))
        .where(
            RecordCategory.build_kind == origin.build_kind,
            RecordCategory.edition == origin.edition,
            func.jsonb_array_length(RecordCategory.restriction_values) == 0,
        )
        .distinct()
    )
    tags = await _tags(session, {*known, *current})
    implied: defaultdict[int, set[int]] = defaultdict(set)
    for source, target in await session.execute(
        select(TagImplication.source_tag_id, TagImplication.target_tag_id).where(
            TagImplication.build_kind == origin.build_kind
        )
    ):
        implied[source].add(target)
    lineages = {tag_id: _with_implied(tag_id, implied) for tag_id in {*tags, *current}}
    families = {tag.id: tag.family.key for tag in tags.values() if tag.family is not None}

    def exclusive(one: int, other: int) -> bool:
        shared = lineages[one] & lineages[other]
        if one in shared or other in shared:
            return True
        family = families.get(one)
        return family is not None and family == families.get(other) and family in {families.get(id_) for id_ in shared}

    toggles: list[_RestrictionToggle] = []
    for tag in sorted(tags.values(), key=lambda tag: (tag.display_name, tag.id)):
        if tag.id == trapdoor_id:
            continue
        if tag.id in current:
            toggles.append(_RestrictionToggle(tag, sorted(current - {tag.id}), selected=True))
            continue
        replaced = {tag_id for tag_id in current if exclusive(tag_id, tag.id)}
        names = tuple(tags[tag_id].label for tag_id in sorted(replaced) if tag_id in tags)
        toggles.append(_RestrictionToggle(tag, sorted(current - replaced | {tag.id}), replaces=names))
    return toggles


def _with_implied(tag_id: int, implied: Mapping[int, Collection[int]]) -> set[int]:
    found = {tag_id}
    pending = [tag_id]
    while pending:
        new = set(implied.get(pending.pop(), ())) - found
        found |= new
        pending.extend(new)
    return found


async def _tags(session: AsyncSession, tag_ids: Collection[int]) -> dict[int, TagDefinition]:
    """The public tags among `tag_ids`."""
    if not tag_ids:
        return {}
    tags = await session.scalars(
        select(TagDefinition).where(
            TagDefinition.id.in_(tag_ids),
            ~TagDefinition.withdrawn,
            TagDefinition.moderation_status == TagModerationStatus.APPROVED,
        )
    )
    return {tag.id: tag for tag in tags}
