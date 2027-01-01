"""Work out who holds a door record at any opening, whether or not Squid keeps a record for it."""

from collections import defaultdict
from collections.abc import Collection, Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from itertools import product
from typing import Self

import anyio

from squid.core.builds.application.queries import PublicBuildMention, PublicBuildSummary
from squid.core.builds.domain import DOOR_ORIENTATIONS, DoorOrientation, StoredDoorOrientation
from squid.core.builds.domain.door_openings import DoorAtOpening
from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.openings import Opening
from squid.core.cache import TtlCache
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import ValidationError
from squid.core.filters import SetMatchMode
from squid.core.records.application.candidates import CandidateBuild, CandidateTag, door_category
from squid.core.records.application.doors.live import (
    DoorRecordCategory,
    DoorRecordLookup,
    DoorRecordQuery,
    evaluate_door_record,
)
from squid.core.records.application.doors.multi_size_records import StoredMultiSizeRecord, door_record_name
from squid.core.records.application.ports import PublicRecordUnitOfWork, RecordBuildReader
from squid.core.records.application.read_models import (
    RecordListFilters,
    RecordViewer,
    SavedRecord,
    SavedSize,
)
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut, RulesTitleFormatter
from squid.core.records.domain.categories import CategoryIdentity, CategorySearch, DoorShape
from squid.core.records.domain.holdings import MultiSizeRecordRef
from squid.core.records.domain.models import RecordTagRole
from squid.core.records.errors import NoMatchingRecordCategoryError
from squid.core.tags.domain.models import TagLink
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.domain import Edition

_LARGEST_SIDE = 2**31 - 1
GRID_SIDE = 8
"""The width and height up to which `OpeningSizes` works out every opening."""


class NoHolderReason(StrEnum):
    """Why nobody holds a record at an opening."""

    NO_DOOR = "no_door"
    """No known door reaches it."""
    UNKNOWN_LIMITS = "unknown_limits"
    """A door might reach it, but how far that door goes isn't known."""
    UNKNOWN_MEASUREMENT = "unknown_measurement"
    """A door reaches it, but what the record compares, such as its volume, isn't known."""


@dataclass(frozen=True, slots=True)
class OpeningRecord:
    """Who holds a door record at one opening, worked out from the doors as they are now.

    `record_id` is null until someone saves the record. A saved record stays unpublished until
    its first computation finishes.
    """

    category: CategorySearch
    criterion: RecordCriterion
    catalogue_name: CatalogueName
    record_id: int | None
    published: bool
    holders: tuple[PublicBuildSummary, ...]
    """Expandable doors are also measured at this opening."""
    no_holder: NoHolderReason | None


@dataclass(frozen=True, slots=True)
class OpeningRecordDetail(OpeningRecord):
    runners_up: tuple[PublicBuildSummary, ...] = ()
    """Who would hold it without the holders."""
    unclear: tuple[PublicBuildSummary, ...] = ()
    """Doors that might reach this opening."""
    multi_size_records: tuple[MultiSizeRecordRef, ...] = ()
    """The records over many openings that include this one."""
    tag_links: tuple[TagLink, ...] = ()
    viewer: RecordViewer | None = None


@dataclass(frozen=True, slots=True)
class SizeRecord:
    """Who holds the smallest door at one opening of a category."""

    opening: Opening
    catalogue_name: CatalogueName
    record_id: int | None
    """The published record, or null where Squid only calculates one."""
    volume: int | None
    holders: tuple[PublicBuildMention, ...]


@dataclass(frozen=True, slots=True)
class OpeningSizes:
    """A category's smallest doors at other sizes, by width, height and depth.

    `sizes` has the openings that somebody holds: at the depth asked for, every published record,
    the grid up to `GRID_SIDE` and the openings one block away; at other depths, the
    published records over one block deep and the same width and height one block deep.
    """

    sizes: tuple[SizeRecord, ...]


@dataclass(frozen=True, slots=True)
class OpeningRecords:
    """The records a listing narrowed to one opening leaves out because they aren't saved.

    `no_holder` says why nobody holds any record there. It is null when somebody does, or when
    the filters ask for something only saved records can answer.
    """

    items: tuple[OpeningRecord, ...] = ()
    no_holder: NoHolderReason | None = None


@dataclass(frozen=True, slots=True)
class OpeningRecordQuery:
    """One door record, named by its category's current or former tag slugs and an opening."""

    opening: Opening
    pattern_slugs: tuple[str, ...]
    restriction_slugs: tuple[str, ...] = ()
    door_type: DoorOrientation = "Door"
    edition: Edition = "Java"
    criterion: RecordCriterion = RecordCriterion.SMALLEST
    version: str = RecordVersionShortcut.ALL_TIME

    def __post_init__(self) -> None:
        if self.criterion is RecordCriterion.FRONTIER:
            msg = "A frontier has no single holder at an opening."
            raise ValidationError(msg)
        if max(self.opening) > _LARGEST_SIDE:
            msg = "That opening is too large."
            raise ValidationError(msg)

    def category(self, tags: Mapping[str, CandidateTag], trapdoor: CandidateTag | None) -> DoorTags:
        """Find the query's tags in `tags`, by slug. Raise `NoMatchingRecordCategoryError` if one is missing.

        `trapdoor` is the restriction that a trapdoor's door type stands for.
        """
        patterns = tuple(tags.get(slug) for slug in self.pattern_slugs)
        restrictions = tuple(tags.get(slug) for slug in self.restriction_slugs)
        types = tuple(tag for tag in patterns if tag is not None and tag.kind is RecordTagRole.PATTERN)
        chosen = tuple(tag for tag in restrictions if tag is not None and tag.kind is RecordTagRole.RESTRICTION)
        category = DoorTags.of_type(self.door_type, self.edition, types, chosen, trapdoor)
        if category is None or not types or len(types) != len(patterns) or len(chosen) != len(restrictions):
            raise NoMatchingRecordCategoryError(kind=BuildKind.DOOR.value, category=repr(self))
        return category


@dataclass(frozen=True, slots=True)
class DoorTags:
    """The tags that name a door category at every opening."""

    edition: Edition
    orientation: StoredDoorOrientation
    patterns: tuple[CandidateTag, ...]
    restrictions: tuple[CandidateTag, ...] = ()

    @classmethod
    def of_type(
        cls,
        door_type: DoorOrientation,
        edition: Edition,
        patterns: tuple[CandidateTag, ...],
        restrictions: tuple[CandidateTag, ...],
        trapdoor: CandidateTag | None,
    ) -> Self | None:
        """Name a category by door type, or return None when no category has that type and those restrictions.

        A trapdoor is a skydoor with the `trapdoor` restriction, so that restriction needs the type.
        """
        if door_type != "Trapdoor":
            return cls(edition, door_type, patterns, restrictions) if trapdoor not in restrictions else None
        if trapdoor is None:
            return None
        return cls(edition, "Skydoor", patterns, tuple(dict.fromkeys((*restrictions, trapdoor))))

    @property
    def filters(self) -> DoorRecordCategory:
        return DoorRecordCategory(
            edition=self.edition,
            orientation=self.orientation,
            pattern_ids=frozenset(tag.id for tag in self.patterns),
            restriction_ids=frozenset(tag.id for tag in self.restrictions),
        )

    def at(self, opening: Opening) -> CategoryIdentity:
        return self.filters.identity_for_opening(opening)

    def name(self, opening: Opening, criterion: RecordCriterion) -> CatalogueName:
        size = DoorShape.at_opening(opening, self.orientation, ()).size
        formatter = RulesTitleFormatter()
        text = formatter.format_door(
            replace(
                door_category(size, self.orientation, self.patterns, self.restrictions),
                record_opening=True,
            )
        )
        if self.edition == "Bedrock":
            text = text.for_edition(self.edition)
        return door_record_name(formatter.format_record(criterion, text), [tag.id for tag in self.restrictions])


@dataclass(frozen=True, slots=True)
class _Standing:
    """How a category's doors compare at one opening, as build IDs."""

    tags: DoorTags
    opening: Opening
    holder_ids: tuple[int, ...]
    unclear_ids: tuple[int, ...]
    no_holder: NoHolderReason | None
    volume: int | None
    """The holders' volume, when it is known."""

    @classmethod
    def compare(
        cls, tags: DoorTags, opening: Opening, criterion: RecordCriterion, sources: Sequence[CandidateBuild]
    ) -> Self:
        request = DoorRecordLookup(**dict(tags.filters), opening=opening, criterion=criterion)
        result = evaluate_door_record(request, sources, evaluated_at=datetime.now(UTC))
        found = {c.membership for c in result.configurations}
        if result.ranking.holder_ids:
            reason = None
        elif PointStatus.SUPPORTED in found:
            reason = NoHolderReason.UNKNOWN_MEASUREMENT
        elif PointStatus.UNRESOLVED in found:
            reason = NoHolderReason.UNKNOWN_LIMITS
        else:
            reason = NoHolderReason.NO_DOOR
        reaching = {c.build_id for c in result.configurations if c.membership is PointStatus.SUPPORTED}
        unclear = {c.build_id for c in result.configurations if c.membership is PointStatus.UNRESOLVED}
        winners = (result.configurations[id_] for id_ in result.holder_configuration_ids)
        volume = min((winner.volume for winner in winners if winner.volume is not None), default=None)
        return cls(tags, opening, result.ranking.holder_ids, tuple(sorted(unclear - reaching)), reason, volume)

    @property
    def identity(self) -> CategoryIdentity:
        return self.tags.at(self.opening)


@dataclass(frozen=True, slots=True)
class OpeningComparison:
    """The unsaved records at a listing's opening, before their names and builds are loaded."""

    held: tuple[_Standing, ...] = ()
    no_holder: NoHolderReason | None = None
    saved: Mapping[CategoryIdentity, SavedRecord] = field(default_factory=dict)
    slugs: Mapping[int, str] = field(default_factory=dict)
    trapdoor_id: int | None = None
    sources: tuple[CandidateBuild, ...] = ()
    """The holders."""


class OpeningRecordService:
    """Answer for door records at openings nobody has saved.

    The comparison reads every expandable door, so `lookups` bounds how many run at once and
    `comparisons` and `sizes` keep answers until records are next published.
    """

    def __init__(
        self,
        builds: RecordBuildReader,
        *,
        uow_factory: UnitOfWorkFactory[PublicRecordUnitOfWork],
        lookups: anyio.CapacityLimiter,
        comparisons: TtlCache[Hashable, OpeningComparison],
        sizes: TtlCache[Hashable, OpeningSizes],
    ) -> None:
        self._builds = builds
        self._uow_factory = uow_factory
        self._limiter = lookups
        self._comparisons = comparisons
        self._sizes = sizes

    async def get(self, query: OpeningRecordQuery) -> OpeningRecordDetail:
        """Return one record with what surrounds it."""
        async with self._uow_factory() as uow:
            # Reading the doors first pins one snapshot for the rest.
            sources = await uow.record_candidates.list_for_door_openings(
                (query.opening,), _orientations((query.door_type,)), edition=query.edition
            )
            trapdoor = await uow.record_candidates.trapdoor()
            tags = query.category(
                await uow.record_candidates.tags((*query.pattern_slugs, *query.restriction_slugs)), trapdoor
            )
            scope = await uow.record_queries.scope(RecordListFilters(edition=query.edition, version=query.version))
            entrants = tags.filters.matching_sources(_in_scope(sources, scope), None)
            identity = tags.at(query.opening)
            saved = await uow.record_queries.saved_records([identity], query.criterion, scope)
            slugs, links = await uow.record_queries.category_tags(
                (*identity.shape.pattern_ids, *identity.restriction_ids)
            )
            wider: tuple[StoredMultiSizeRecord, ...] = ()
            regions = DoorRecordQuery.comparing(identity, next(iter(scope), None) if scope else None)
            if query.criterion is RecordCriterion.SMALLEST and regions is not None:
                wider = tuple(
                    record
                    for record in await uow.multi_size_records.current((regions,))
                    if record.span.contains(query.opening)
                    and (
                        record.release is None
                        if scope is None
                        else record.release and record.release.version_id in scope
                    )
                )
        here, runners_up = await anyio.to_thread.run_sync(_standing, query, tags, entrants, limiter=self._limiter)
        named = await self._summaries((here,), entrants, extra=(*runners_up, *here.unclear_ids))
        trapdoor_id = trapdoor.id if trapdoor is not None else None
        record = _record(here, query.criterion, slugs, trapdoor_id, saved, named)
        return OpeningRecordDetail(
            category=replace(record.category, version_id=next(iter(scope), None) if scope else None),
            criterion=record.criterion,
            catalogue_name=record.catalogue_name,
            record_id=record.record_id,
            published=record.published,
            holders=record.holders,
            no_holder=record.no_holder,
            runners_up=named.at(query.opening, runners_up),
            unclear=named.at(query.opening, here.unclear_ids),
            multi_size_records=tuple(record.ref() for record in wider),
            tag_links=links,
        )

    async def sizes(self, query: OpeningRecordQuery) -> OpeningSizes:
        """Return who holds the query's record at other openings."""
        async with self._uow_factory() as uow:
            marker = await uow.record_queries.publication_marker()
        return await self._sizes.get((query, marker), lambda: self._load_sizes(query))

    async def _load_sizes(self, query: OpeningRecordQuery) -> OpeningSizes:
        width, height, depth = query.opening
        flat = (width, height, 1)
        computed = {
            query.opening,
            flat,
            *_neighbours(query.opening),
            *((w, h, depth) for w, h in product(range(1, GRID_SIDE + 1), repeat=2)),
        }
        async with self._uow_factory() as uow:
            trapdoor = await uow.record_candidates.trapdoor()
            tags = query.category(
                await uow.record_candidates.tags((*query.pattern_slugs, *query.restriction_slugs)), trapdoor
            )
            scope = await uow.record_queries.scope(RecordListFilters(edition=query.edition, version=query.version))
            saved = await uow.record_queries.saved_sizes(tags.at(query.opening), query.criterion, scope)
        unsaved = computed - saved.keys()
        async with self._uow_factory() as uow:
            sources = await uow.record_candidates.list_for_door_openings(
                unsaved,
                _orientations((query.door_type,)),
                edition=query.edition,
                pattern_slugs=query.pattern_slugs,
            )
        entrants = tags.filters.matching_sources(_in_scope(sources, scope), None)

        def compare() -> list[tuple[Opening, CatalogueName, SavedSize]]:
            found = {
                opening: size for opening, size in saved.items() if opening[2] > 1 or depth == 1 or opening == flat
            }
            for opening in unsaved:
                standing = _Standing.compare(tags, opening, query.criterion, entrants)
                if standing.holder_ids:
                    found[opening] = SavedSize(None, standing.holder_ids, standing.volume)
            return [(opening, tags.name(opening, query.criterion), found[opening]) for opening in sorted(found)]

        found = await anyio.to_thread.run_sync(compare, limiter=self._limiter)
        ids = tuple(dict.fromkeys(id_ for _, _, size in found for id_ in size.holder_ids))
        builds = {build.build_id: build for build in await self._builds.get_public_mentions(ids)}
        return OpeningSizes(
            tuple(
                SizeRecord(opening, name, size.record_id, size.volume, holders)
                for opening, name, size in found
                if (holders := tuple(builds[id_] for id_ in size.holder_ids if id_ in builds))
            ),
        )

    async def listing(self, filters: RecordListFilters) -> OpeningRecords:
        """Return the unsaved records a listing's filters name at its one opening, one per door type and pattern."""
        opening = filters.door_opening.chosen
        criterion = next(iter(filters.criteria), RecordCriterion.SMALLEST)
        if (
            opening is None
            or max(opening) > _LARGEST_SIDE
            or filters.edition is None
            or filters.query
            or filters.narrows_holders
            or filters.extender_directions
            or criterion is RecordCriterion.FRONTIER
            or (filters.build_kinds and BuildKind.DOOR not in filters.build_kinds)
        ):
            return OpeningRecords()
        door_types = filters.door_orientations or tuple(DOOR_ORIENTATIONS)
        edition = filters.edition

        async def compare() -> OpeningComparison:
            async with self._uow_factory() as uow:
                sources = await uow.record_candidates.list_for_door_openings(
                    (opening,), _orientations(door_types), edition=edition
                )
                trapdoor = await uow.record_candidates.trapdoor()
                tags = await uow.record_candidates.tags((*filters.pattern_slugs, *filters.restriction_slugs))
                if not tags.keys() >= {*filters.pattern_slugs, *filters.restriction_slugs}:
                    return OpeningComparison()
                scope = await uow.record_queries.scope(filters)
                standings = await anyio.to_thread.run_sync(
                    _by_category,
                    filters,
                    door_types,
                    edition,
                    opening,
                    criterion,
                    tags,
                    trapdoor,
                    _in_scope(sources, scope),
                    limiter=self._limiter,
                )
                held = [standing for standing in standings if standing.no_holder is None]
                if not held:
                    reasons = {standing.no_holder for standing in standings}
                    # The most hopeful reason comes last.
                    reason = next((reason for reason in reversed(NoHolderReason) if reason in reasons), None)
                    return OpeningComparison(no_holder=reason or NoHolderReason.NO_DOOR)
                saved = await uow.record_queries.saved_records([each.identity for each in held], criterion, scope)
                held = [each for each in held if (record := saved.get(each.identity)) is None or not record.published]
                ids = {
                    id_ for each in held for id_ in (*each.identity.shape.pattern_ids, *each.identity.restriction_ids)
                }
                slugs, _ = await uow.record_queries.category_tags(ids)
            holders = {id_ for each in held for id_ in each.holder_ids}
            return OpeningComparison(
                held=tuple(held),
                saved=saved,
                slugs=slugs,
                trapdoor_id=trapdoor.id if trapdoor is not None else None,
                sources=tuple(source for source in sources if source.candidate.build_id in holders),
            )

        async with self._uow_factory() as uow:
            marker = await uow.record_queries.publication_marker()
        found = await self._comparisons.get((filters, marker), compare)
        named = await self._summaries(found.held, found.sources)
        records = [
            _record(standing, criterion, found.slugs, found.trapdoor_id, found.saved, named) for standing in found.held
        ]
        return OpeningRecords(
            tuple(
                sorted(
                    records,
                    key=lambda record: (
                        door_types.index(record.category.door_orientation or "Door"),
                        len(record.category.pattern_slug),
                        record.catalogue_name.inline,
                    ),
                )
            ),
            found.no_holder,
        )

    async def _summaries(
        self, standings: Sequence[_Standing], sources: Sequence[CandidateBuild], *, extra: Collection[int] = ()
    ) -> _Summaries:
        ids = tuple(dict.fromkeys((*(id_ for each in standings for id_ in each.holder_ids), *extra)))
        builds = await self._builds.get_public_summaries(ids, include_holding=False)
        return _Summaries(
            {build.id: build for build in builds},
            {source.candidate.build_id: source for source in sources},
        )


@dataclass(frozen=True, slots=True)
class _Summaries:
    builds: Mapping[int, PublicBuildSummary]
    sources: Mapping[int, CandidateBuild]

    def at(self, opening: Opening, build_ids: Sequence[int]) -> tuple[PublicBuildSummary, ...]:
        """The public builds among `build_ids`, with expandable doors measured at `opening`."""
        return tuple(
            build.at_opening(None if formulas is None else DoorAtOpening.from_formulas(formulas, opening))
            for build_id in build_ids
            if (build := self.builds.get(build_id)) is not None
            for formulas in (self.sources[build_id].formulas,)
        )


def _record(
    standing: _Standing,
    criterion: RecordCriterion,
    slugs: Mapping[int, str],
    trapdoor_id: int | None,
    saved: Mapping[CategoryIdentity, SavedRecord],
    named: _Summaries,
) -> OpeningRecord:
    identity = standing.identity
    category = identity.search(slugs, trapdoor_id=trapdoor_id)
    assert category is not None, "Every category here is a sized door with patterns and no limits."
    record = saved.get(identity)
    return OpeningRecord(
        category=category,
        criterion=criterion,
        catalogue_name=standing.tags.name(standing.opening, criterion),
        record_id=None if record is None else record.record_id,
        published=record is not None and record.published,
        holders=named.at(standing.opening, standing.holder_ids),
        no_holder=standing.no_holder,
    )


def _orientations(door_types: Collection[DoorOrientation]) -> frozenset[StoredDoorOrientation]:
    """The stored orientations of doors of `door_types`."""
    return frozenset("Skydoor" if door_type == "Trapdoor" else door_type for door_type in door_types)


def _in_scope(sources: Sequence[CandidateBuild], scope: frozenset[int] | None) -> Sequence[CandidateBuild]:
    return sources if scope is None else [source for source in sources if not scope.isdisjoint(source.version_ids)]


def _neighbours(opening: Opening) -> tuple[Opening, ...]:
    """The openings of the same depth one block narrower, wider, shorter and taller."""
    width, height, depth = opening
    nearby = (
        (width - 1, height, depth),
        (width + 1, height, depth),
        (width, height - 1, depth),
        (width, height + 1, depth),
    )
    return tuple(each for each in nearby if min(each) >= 1 and max(each) <= _LARGEST_SIDE)


def _standing(
    query: OpeningRecordQuery, tags: DoorTags, entrants: Sequence[CandidateBuild]
) -> tuple[_Standing, tuple[int, ...]]:
    """Compare the entrants at the query's opening, with and without the holders."""
    here = _Standing.compare(tags, query.opening, query.criterion, entrants)
    others = [source for source in entrants if source.candidate.build_id not in here.holder_ids]
    runners_up = _Standing.compare(tags, query.opening, query.criterion, others).holder_ids if here.holder_ids else ()
    return here, runners_up


def _by_category(
    filters: RecordListFilters,
    door_types: Sequence[DoorOrientation],
    edition: Edition,
    opening: Opening,
    criterion: RecordCriterion,
    tags: Mapping[str, CandidateTag],
    trapdoor: CandidateTag | None,
    sources: Sequence[CandidateBuild],
) -> list[_Standing]:
    """Compare `sources` in each category the filters name that some door belongs to."""
    patterns = frozenset(tags[slug].id for slug in filters.pattern_slugs)
    restrictions = tuple(tags[slug] for slug in filters.restriction_slugs)
    choices = [(tag,) for tag in restrictions] if filters.restriction_match is SetMatchMode.ANY else [restrictions]
    groups: dict[tuple[str, frozenset[int]], list[CandidateBuild]] = defaultdict(list)
    for source in sources:
        if edition not in source.editions or source.door is None:
            continue
        types = frozenset(tag.id for tag in source.for_edition(edition).types)
        wanted = {
            SetMatchMode.ANY: not patterns or not patterns.isdisjoint(types),
            SetMatchMode.ALL: patterns <= types,
            SetMatchMode.EXACT: patterns == types,
        }[filters.pattern_match]
        if types and wanted:
            groups[source.door.orientation, types].append(source)
    standings: list[_Standing] = []
    for (orientation, _), members in groups.items():
        patterns_of_group = members[0].for_edition(edition).types
        for door_type, chosen in product(door_types, choices or [()]):
            category = DoorTags.of_type(door_type, edition, patterns_of_group, chosen, trapdoor)
            if category is None or category.orientation != orientation:
                continue
            if entrants := category.filters.matching_sources(members, None):
                standings.append(_Standing.compare(category, opening, criterion, entrants))
    return standings
