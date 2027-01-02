"""Work out which builds compete with each other, and the categories their restrictions make."""

from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cached_property

from squid.core.builds.domain.models import BuildKind
from squid.core.errors import DataIntegrityError
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.doors.categories import family_at_category
from squid.core.records.application.restrictions import (
    can_combine,
    matching_restrictions,
    observed_limits,
    qualifies,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
)
from squid.core.records.domain.categories import (
    CategoryIdentity,
    CategoryShape,
    DoorShape,
    ExtenderShape,
    FlightShape,
    PatternShape,
)
from squid.core.versions.domain import Edition
from squid_i18n import md_tr

type Limits = dict[int, tuple[Decimal | str | bool, ...]]
type _DoorKind = tuple[str, tuple[int, ...]]
"""A door's orientation and pattern IDs."""


@dataclass(frozen=True, slots=True)
class CategoryMembers:
    """The builds in one category. `choices` are its restrictions, taken from any build that has them."""

    identity: CategoryIdentity
    choices: tuple[CandidateTag, ...]
    builds: tuple[CandidateBuild, ...]

    @property
    def restrictions(self) -> tuple[CandidateTag, ...]:
        """The first build's restriction tags, at the category's limits."""
        own = {tag.id: tag for tag in self.builds[0].restrictions}
        return tuple(replace(own[tag.id], category_value=tag.category_value) for tag in self.choices)


class Bracket:
    """Builds that compete before restrictions narrow them, such as every 3x3 door.

    Every category with the unrestricted identity `base` draws its members from here.
    """

    def __init__(self, base: CategoryIdentity, builds: Iterable[CandidateBuild]) -> None:
        self.base = base
        self.builds = tuple(builds)
        self._tags = [{tag.id: tag for tag in build.restrictions} for build in self.builds]
        # Bit i of a mask stands for builds[i].
        self._whole = sum(1 << i for i, build in enumerate(self.builds) if not build.per_tile)
        self._everyone = (1 << len(self.builds)) - 1
        self._valued = sorted({tag.id for own in self._tags for tag in own.values() if tag.assigned_value is not None})
        self._meeting: dict[tuple[int, object], int] = {}
        self._selected: dict[int, tuple[CandidateBuild, ...]] = {}

    def limits_within(self, limits: Limits) -> tuple[tuple[int, tuple[Decimal | str | bool, ...]], ...]:
        """The part of `limits` that decides this bracket's categories."""
        return tuple((tag_id, limits[tag_id]) for tag_id in self._valued if tag_id in limits)

    def categories(
        self, limits: Limits, *, max_size: int, entrants: Iterable[CandidateBuild] | None = None
    ) -> Iterator[CategoryMembers]:
        """Yield each category that one of `entrants`, by default every build, enters with at most `max_size` restrictions."""
        seen: set[tuple[tuple[int, object], ...]] = set()
        for build in self.builds if entrants is None else entrants:
            groups = restriction_choice_groups(build, limits)
            for choices in restriction_combinations(groups, kind=build.kind, max_size=max_size):
                key = tuple((tag.id, tag.category_value) for tag in choices)
                if key not in seen:
                    seen.add(key)
                    yield self.members(choices)

    def members(self, choices: tuple[CandidateTag, ...]) -> CategoryMembers:
        """Find the builds that meet every one of `choices`, sorted by tag ID."""
        # A door compared by its tile competes only where the category says so.
        met = self._everyone if any(tag.per_tile for tag in choices) else self._whole
        for tag in choices:
            key = tag.id, tag.category_value
            if key not in self._meeting:
                self._meeting[key] = sum(1 << i for i, own in enumerate(self._tags) if qualifies(own.get(tag.id), tag))
            met &= self._meeting[key]
        if met not in self._selected:
            self._selected[met] = tuple(build for i, build in enumerate(self.builds) if met >> i & 1)
        identity = CategoryIdentity(
            self.base.shape, tuple(tag.id for tag in choices), restriction_values(choices), self.base.edition
        )
        return CategoryMembers(identity, choices, self._selected[met])

    def category(self, identity: CategoryIdentity) -> CategoryMembers | None:
        """Find the members of a category known only by its identity, or None if it has none."""
        values = {tag_id: (operator, value) for tag_id, operator, value in identity.restriction_values}
        for tags in self._tags:
            if (choices := matching_restrictions(tags, identity.restriction_ids, values)) is not None:
                return replace(self.members(choices), identity=identity)
        return None


class EditionBuilds:
    """One edition's builds, from which version scopes are drawn.

    Most releases have the same builds at most sizes. Scopes share what they work out here,
    so comparing one more release costs only what differs in it.
    """

    def __init__(
        self, builds: Iterable[CandidateBuild], edition: Edition, requested: tuple[CategoryIdentity, ...] = ()
    ) -> None:
        """`builds` must already be narrowed to `edition`."""
        self.edition: Edition = edition
        self.builds = tuple(builds)
        self.requested: dict[CategoryIdentity, list[CategoryIdentity]] = defaultdict(list)
        """The requested categories at each unrestricted category."""
        for identity in requested:
            self.requested[identity.without_restrictions()].append(identity)
        self.entries = {
            b.candidate.build_id: unrestricted_entries(b, edition) for b in self.builds if b.formulas is None
        }
        """Each fixed build's unrestricted categories, as `unrestricted_entries` gives them."""
        self._reached: dict[tuple[int, CategoryIdentity], CandidateBuild | None] = {}
        self._brackets: dict[tuple[CategoryIdentity, tuple[int, ...]], Bracket] = {}

    def scope(self, version_id: int | None) -> ScopePool:
        """The builds eligible at one version, or all of them for all-time."""
        return ScopePool(self, tuple(b for b in self.builds if version_id is None or version_id in b.version_ids))

    def at_size(self, family: CandidateBuild, base: CategoryIdentity) -> CandidateBuild | None:
        """Give an expandable door the size of `base`, or return None if it doesn't compete there."""
        key = family.candidate.build_id, base
        if key not in self._reached:
            self._reached[key] = family_at_category(family, base)
        return self._reached[key]

    def bracket(self, base: CategoryIdentity, builds: tuple[CandidateBuild, ...]) -> Bracket:
        key = base, tuple(build.candidate.build_id for build in builds)
        if (found := self._brackets.get(key)) is None:
            found = self._brackets[key] = Bracket(base, builds)
        return found


class ScopePool:
    """The builds eligible in one version scope of one edition, and the sizes they compete at.

    A fixed build has one size. An expandable door competes at every size that a fixed door has
    or someone requested, unless its formulas rule the size out.
    """

    def __init__(self, edition_builds: EditionBuilds, builds: tuple[CandidateBuild, ...]) -> None:
        self._shared = edition_builds
        self.edition: Edition = edition_builds.edition
        self.builds = builds
        self._fixed: dict[CategoryIdentity, list[CandidateBuild]] = defaultdict(list)
        self._families: dict[_DoorKind, list[CandidateBuild]] = defaultdict(list)
        for build in builds:
            if build.formulas is None:
                for base, entrant in edition_builds.entries[build.candidate.build_id].items():
                    self._fixed[base].append(entrant)
            elif build.door is not None:
                self._families[build.door.orientation, tuple(sorted(tag.id for tag in build.types))].append(build)
        self.sizes = self._fixed.keys() | edition_builds.requested.keys()
        """The unrestricted category at each size something competes at."""
        self._sizes_of: dict[_DoorKind, list[CategoryIdentity]] = defaultdict(list)
        for base in self.sizes:
            if isinstance(base.shape, DoorShape):
                self._sizes_of[base.shape.orientation, base.shape.pattern_ids].append(base)
        self._brackets: dict[CategoryIdentity, Bracket] = {}

    @cached_property
    def limits(self) -> Limits:
        """The values that builds competing at some size have for each restriction with a limit."""
        return observed_limits(tuple(self.limiting_builds()))

    def shapes_without(self, build_ids: frozenset[int]) -> set[CategoryShape]:
        """The sizes that stay when these builds leave: requested ones and those of the other fixed builds."""
        return {base.shape for base in self._shared.requested} | {
            base.shape
            for base, builds in self._fixed.items()
            if any(build.candidate.build_id not in build_ids for build in builds)
        }

    def bracket(self, base: CategoryIdentity) -> Bracket:
        """The fixed builds at the unrestricted category `base`, then the expandable doors competing there.

        `base` need not be one of `sizes`.
        """
        if (found := self._brackets.get(base)) is None:
            shape = base.shape
            families = (
                self._families.get((shape.orientation, shape.pattern_ids), ()) if isinstance(shape, DoorShape) else ()
            )
            projected = (self._at(family, base) for family in families)
            builds = (*self._fixed.get(base, ()), *(family for family in projected if family is not None))
            found = self._brackets[base] = self._shared.bracket(base, builds)
        return found

    def brackets_of(self, build: CandidateBuild) -> Iterator[Bracket]:
        """The bracket at each of `sizes` where `build` competes."""
        if build.formulas is None:
            yield from map(self.bracket, self._shared.entries[build.candidate.build_id])
        elif build.door is not None:
            kind = build.door.orientation, tuple(sorted(tag.id for tag in build.types))
            for base in self._sizes_of.get(kind, ()):
                if self._at(build, base) is not None:
                    yield self.bracket(base)

    def brackets_across_sizes(self) -> Iterator[Bracket]:
        """Expandable doors with every fixed door of their orientation and patterns, whatever its size."""
        doors: dict[_DoorKind, list[CandidateBuild]] = defaultdict(list)
        for base, builds in self._fixed.items():
            if isinstance(base.shape, DoorShape):
                doors[base.shape.orientation, base.shape.pattern_ids].extend(builds)
        for kind, families in self._families.items():
            yield Bracket(category_identity(families[0], self.edition), (*doors[kind], *families))

    def limiting_builds(self) -> Iterator[CandidateBuild]:
        """Builds that set the limits of categories: those with a restriction value that compete at some size."""
        yield from (build for build in self.builds if build.formulas is None and build.has_restriction_values)
        for kind, families in self._families.items():
            for family in families:
                if not family.has_restriction_values:
                    continue
                if any(self._at(family, base) is not None for base in self._sizes_of.get(kind, ())):
                    yield family

    def requested_at(self, base: CategoryIdentity) -> Iterator[CategoryMembers]:
        """The requested categories at one size that a build qualifies for."""
        for identity in self._shared.requested.get(base, ()):
            if (members := self.bracket(base).category(identity)) is not None:
                yield members

    def categories_at(self, base: CategoryIdentity, *, max_size: int) -> dict[CategoryIdentity, CategoryMembers]:
        """Every category at one of `sizes`: those its builds enter with up to `max_size` restrictions, and requested ones."""
        found = {m.identity: m for m in self.bracket(base).categories(self.limits, max_size=max_size)}
        return found | {m.identity: m for m in self.requested_at(base)}

    def find(self, identity: CategoryIdentity, *, max_size: int) -> CategoryMembers | None:
        """Return `categories_at(...)[identity]` without working out the others, or None if it isn't there."""
        base = identity.without_restrictions()
        if base not in self.sizes or (members := self.bracket(base).category(identity)) is None:
            return None
        if identity in self._shared.requested.get(base, ()):
            return members
        observed = all(
            tag.category_value in self.limits.get(tag.id, ())
            for tag in members.choices
            if tag.category_value is not None
        )
        return members if observed and can_combine(members.choices, kind=base.kind, max_size=max_size) else None

    def _at(self, family: CandidateBuild, base: CategoryIdentity) -> CandidateBuild | None:
        # A tile's opening isn't a door size, so no family has to answer for it.
        if (fixed := self._fixed.get(base)) and all(b.per_tile for b in fixed) and base not in self._shared.requested:
            return None
        return self._shared.at_size(family, base)


def unrestricted_entries(source: CandidateBuild, edition: Edition) -> dict[CategoryIdentity, CandidateBuild]:
    """The unrestricted categories a fixed build is in, each with the build as it competes there.

    Only a flying machine is in several: one for each `Flight` it can do, at its speed there.
    """
    if source.kind is not BuildKind.FLYING_MACHINE:
        return {category_identity(source, edition): source}
    return {
        CategoryIdentity(FlightShape(flight), edition=edition): replace(
            source, candidate=replace(source.candidate, pace=pace)
        )
        for flight, pace in source.paces
    }


def category_identity(
    source: CandidateBuild, edition: Edition, restrictions: Sequence[CandidateTag] = ()
) -> CategoryIdentity:
    """The category `source` competes in with `restrictions` chosen from its own."""
    pattern_ids = tuple(sorted(tag.id for tag in source.types))
    if source.kind in (BuildKind.ENTRANCE, BuildKind.UTILITY):
        shape = PatternShape(pattern_ids, source.door_opening)
    elif source.door is not None:
        shape = DoorShape(source.door.size, source.door.orientation, pattern_ids)
    elif source.extender is not None:
        extender = source.extender
        shape = ExtenderShape(
            extender.length,
            extender.orientation,
            pattern_ids,
            # Untyped extenders keep their legacy type name, or Regular, in the identity.
            () if pattern_ids else tuple(name for name in extender.types if isinstance(name, str)) or ("Regular",),
        )
    else:
        build_id = source.candidate.build_id
        raise DataIntegrityError(
            md_tr(
                t"records-candidate-no-typed = Candidate {build_id!s} has no typed category facts.",
            )
        )
    return CategoryIdentity(
        shape, tuple(sorted(tag.id for tag in restrictions)), restriction_values(restrictions), edition
    )
