"""Plan catalogue records and regional door computation for one edition."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal

from squid.core.builds.domain.models import BuildKind
from squid.core.errors import DataIntegrityError
from squid.core.records.application.candidates import CandidateBuild, CandidateTag, serialize_category_value
from squid.core.records.application.computation.affected import Limit, ScopeCategories
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.results import CategoryCandidates, CategoryTable
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import family_at_category
from squid.core.records.application.restrictions import (
    decisive_combinations,
    matching_restrictions,
    observed_limits,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
)
from squid.core.records.domain import TitleFormatter
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape, PatternShape
from squid.core.versions.domain import Edition
from squid_i18n import md_tr


@dataclass(frozen=True, slots=True)
class ReleaseGroup:
    """Releases of one edition with the same eligible builds, so every result is the same.

    `releases` is None for all-time. `scopes` lists the catalogue scopes the release group
    serves, whose category members are kept: all-time and current or former alias targets.
    """

    releases: frozenset[int] | None
    scopes: tuple[int | None, ...]

    @property
    def version_id(self) -> int | None:
        """The version the release group is ranked at, preferring one of its scopes."""
        if self.scopes:
            return self.scopes[0]
        return None if self.releases is None else min(self.releases)


@dataclass(frozen=True, slots=True)
class EditionRecordPlan:
    """Work for one edition.

    Each release group ranks the categories in `keys`, or all of its categories when
    `keys` is None in a full batch. `expected_keys` is set by an audit.
    """

    edition: Edition
    snapshot: RecordSnapshot
    release_groups: tuple[ReleaseGroup, ...]
    keys: frozenset[CategoryIdentity] | None
    expected_keys: frozenset[CategoryIdentity] | None
    refresh_multi_size_records: bool

    @property
    def scopes(self) -> tuple[int | None, ...]:
        return tuple(scope for release_group in self.release_groups for scope in release_group.scopes)


@dataclass(frozen=True, slots=True)
class ScopePool:
    """The candidates eligible in one version scope of one edition.

    `bases` maps each fixed build to its unrestricted category, and `fixed` groups
    fixed builds by it. Requested bases and fixed bases together are the sizes
    families project onto.
    """

    edition: Edition
    candidates: tuple[CandidateBuild, ...]
    bases: dict[int, CategoryIdentity]
    fixed: dict[CategoryIdentity, tuple[CandidateBuild, ...]]
    families: tuple[CandidateBuild, ...]
    requested: tuple[CategoryIdentity, ...]
    _contributors: dict[CategoryIdentity, tuple[CandidateBuild, ...]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )

    @property
    def requested_bases(self) -> frozenset[CategoryIdentity]:
        return frozenset(identity.without_restrictions() for identity in self.requested)

    @property
    def concrete(self) -> frozenset[CategoryIdentity]:
        # A tile's opening isn't a door size, so no family has to answer for it.
        return self.requested_bases.union(
            base for base, members in self.fixed.items() if not all(member.per_tile for member in members)
        )

    def contributors(self, base: CategoryIdentity, *, eager: bool = False) -> tuple[CandidateBuild, ...]:
        """The fixed builds in `base` and the families competing at its size, given that size.

        They come in scope order, or with fixed builds first as eager categories list them.
        """
        found = self._contributors.get(base)
        if found is None:
            fixed = {c.candidate.build_id for c in self.fixed.get(base, ())}
            members: list[CandidateBuild] = []
            for candidate in self.candidates:
                if base.edition not in candidate.editions:
                    continue
                if candidate.formulas is not None:
                    projected = family_at_category(candidate.for_edition(base.edition), base, competing_only=True)
                    if projected is not None:
                        members.append(projected)
                elif candidate.candidate.build_id in fixed:
                    members.append(candidate.for_edition(base.edition))
            found = self._contributors[base] = tuple(members)
        if eager:
            return tuple(sorted(found, key=lambda c: c.formulas is not None))
        return found


class RecordPlanner:
    def __init__(self, formatter: TitleFormatter, category_limit: int) -> None:
        self._formatter = formatter
        self.category_limit = category_limit

    def plan(self, inputs: RecordSnapshot, edition: Edition) -> EditionRecordPlan:
        """Group releases with the same eligible builds and find the categories a batch must rank.

        An incremental batch works out the affected categories in every release group and
        ranks their union everywhere, so each title is complete across releases.
        """
        snapshot = inputs.for_edition(edition)
        release_groups = self._release_groups(snapshot, edition)
        keys: set[CategoryIdentity] | None = None
        expected: set[CategoryIdentity] | None = None
        if not snapshot.full:
            targets = {key for _, key in snapshot.targets}
            keys = set(targets)
            expected = set(targets) if snapshot.expected_builds is not None else None
            for release_group in release_groups:
                record_rebuild_checkpoint("planning categories")
                scope = self.scope_categories(snapshot, release_group.version_id, edition)
                # Prior memberships are stored per version scope.
                for version_id in release_group.scopes or (release_group.version_id,):
                    scoped = replace(scope, version_id=version_id)
                    keys |= scoped.affected(snapshot.changed_builds, snapshot.prior)
                    if expected is not None and snapshot.expected_builds is not None:
                        expected |= scoped.affected(snapshot.expected_builds, snapshot.prior)
        return EditionRecordPlan(
            edition=edition,
            snapshot=snapshot,
            release_groups=release_groups,
            keys=None if keys is None else frozenset(keys),
            expected_keys=None if expected is None else frozenset(expected),
            refresh_multi_size_records=snapshot.kind is BuildKind.DOOR
            and (snapshot.full or bool(snapshot.changed_builds)),
        )

    @staticmethod
    def _release_groups(snapshot: RecordSnapshot, edition: Edition) -> tuple[ReleaseGroup, ...]:
        members: dict[int, list[int]] = defaultdict(list)
        for source in snapshot.sources:
            for version in source.version_ids:
                if (version in snapshot.bedrock_version_ids) == (edition == "Bedrock"):
                    members[version].append(source.candidate.build_id)
        groups: dict[tuple[int, ...], set[int]] = defaultdict(set)
        for version, ids in members.items():
            groups[tuple(ids)].add(version)
        scopes = [version for version in snapshot.version_ids if version is not None]
        release_groups = [ReleaseGroup(None, (None,) if None in snapshot.version_ids else ())]
        release_groups.extend(
            ReleaseGroup(frozenset(releases), tuple(v for v in scopes if v in releases)) for releases in groups.values()
        )
        # A scope without eligible builds still needs its records retired.
        release_groups.extend(ReleaseGroup(frozenset({v}), (v,)) for v in scopes if v not in members)
        return tuple(release_groups)

    @staticmethod
    def pool(snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopePool:
        scoped = tuple(c for c in snapshot.sources if version_id is None or version_id in c.version_ids)
        bases = {c.candidate.build_id: category_identity(c, edition) for c in scoped if c.formulas is None}
        fixed: dict[CategoryIdentity, list[CandidateBuild]] = defaultdict(list)
        for c in scoped:
            if c.formulas is None:
                fixed[bases[c.candidate.build_id]].append(c)
        families = tuple(c for c in scoped if c.formulas is not None)
        grouped = {base: tuple(members) for base, members in fixed.items()}
        return ScopePool(edition, scoped, bases, grouped, families, snapshot.requested)

    def scope_categories(self, snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopeCategories:
        """Find every category and its members in one version scope, without resolving records."""
        pool = self.pool(snapshot, version_id, edition)
        # Only observed fixed openings seed eager categories. Explicit requests
        # add individual openings; a family's measured example never seeds one.
        fixed = tuple(c for c in pool.candidates if c.formulas is None)
        concrete = sorted(pool.concrete)
        projected = tuple(
            projection
            for candidate in pool.candidates
            if candidate.formulas is not None
            for identity in concrete
            if (projection := family_at_category(candidate, identity, competing_only=True)) is not None
        )
        contributors = (*fixed, *projected)
        categories = self._eager_categories(contributors, edition)
        for identity in snapshot.requested:
            category = self.requested_category(identity, pool.candidates, competing_only=True)
            if category is not None:
                categories.add(category)
        limits: dict[int, frozenset[Limit]] = {}
        for source in contributors:
            values = frozenset(
                (tag.id, serialize_category_value(tag.assigned_value))
                for tag in source.restrictions
                if tag.assigned_value is not None and tag.record_operator is not None
            )
            if values:
                build_id = source.candidate.build_id
                limits[build_id] = limits.get(build_id, frozenset()) | values
        return ScopeCategories(
            version_id=version_id,
            categories=categories,
            limits=limits,
            fixed_categories=pool.bases,
            requested_bases=pool.requested_bases,
        )

    def build_categories(
        self, pool: ScopePool, build_id: int, *, decisive: bool = False, other: CandidateBuild | None = None
    ) -> dict[CategoryIdentity, CategoryCandidates]:
        """Find the categories `scope_categories` would give one build, without planning the rest of the scope.

        Each category comes out with the same members as there. A category's
        limits can come from builds outside it, so those are still gathered
        from the whole scope.

        `decisive` leaves out categories with the same competitors as a broader one,
        whose results are the same. `other` is the build before or after an edit. It counts as
        a competitor, so categories only one of the two enters stay.
        """
        target = next((c for c in pool.candidates if c.candidate.build_id == build_id), None)
        if target is None:
            return {}
        concrete = sorted(pool.concrete)
        if target.formulas is None:
            targets = [target]
        else:
            targets = [p for i in concrete if (p := family_at_category(target, i, competing_only=True)) is not None]
        valued = {tag.id for t in targets for tag in t.restrictions if tag.assigned_value is not None}
        observed = [c for c in pool.candidates if c.formulas is None]
        # Families contribute limits only when they project onto some size.
        observed.extend(
            c
            for c in pool.families
            if any(tag.id in valued for tag in c.restrictions)
            and any(family_at_category(c, i, competing_only=True) for i in concrete)
        )
        limits = observed_limits(observed)
        eager = {
            category_identity(t, pool.edition, selected)
            for t in targets
            for selected in (
                self._decisive_combinations(t, limits, pool, other)
                if decisive
                else restriction_combinations(restriction_choice_groups(t, limits), max_size=self.category_limit)
            )
        }
        bases = {i.without_restrictions() for i in eager}
        requested = {i for i in pool.requested if i.without_restrictions() in bases}
        categories: dict[CategoryIdentity, CategoryCandidates] = {}
        for identity in sorted(eager | requested):
            category = self.category(pool, identity, eager=identity not in requested)
            if category is not None and any(c.build_id == build_id for c in category.candidates):
                categories[identity] = category
        return categories

    def _decisive_combinations(
        self,
        target: CandidateBuild,
        limits: dict[int, tuple[Decimal | str | bool, ...]],
        pool: ScopePool,
        other: CandidateBuild | None,
    ) -> Iterable[tuple[CandidateTag, ...]]:
        base = category_identity(target, pool.edition)
        rivals = [c for c in pool.contributors(base) if c.candidate.build_id != target.candidate.build_id]
        if other is not None and other.formulas is not None:
            other = family_at_category(other, base, competing_only=True)
        if other is not None and category_identity(other, pool.edition) == base:
            rivals.append(other)
        return decisive_combinations(restriction_choice_groups(target, limits), rivals, max_size=self.category_limit)

    def _eager_categories(
        self,
        candidates: Sequence[CandidateBuild],
        edition: Edition,
    ) -> CategoryTable:
        """Generate categories from observed restrictions, bounded by category_limit.

        A build can compete in several categories, including the unrestricted one.
        The limit bounds combinations generated here; explicitly requested exact
        categories are added separately so the limit does not hide those results.
        """
        grouped: dict[CategoryIdentity, list[tuple[CandidateBuild, tuple[CandidateTag, ...]]]] = defaultdict(list)
        limits = observed_limits(candidates)
        for source in candidates:
            choices = restriction_choice_groups(source, limits)
            for selected in restriction_combinations(choices, max_size=self.category_limit):
                identity = category_identity(source, edition, selected)
                grouped[identity].append((source, selected))
        return CategoryTable(grouped, lambda items: self._make_category(items, edition, requested=False))

    def requested_category(
        self,
        identity: CategoryIdentity,
        candidates: Sequence[CandidateBuild],
        *,
        competing_only: bool = False,
    ) -> CategoryCandidates | None:
        """Build the category for one requested exact category, or None if no candidate qualifies.

        With competing_only, families proven absent from the category's opening do
        not qualify; see family_at_category.
        """
        unrestricted = identity.without_restrictions()
        contributors: list[CandidateBuild] = []
        for candidate in candidates:
            if identity.edition not in candidate.editions:
                continue
            candidate = candidate.for_edition(identity.edition)
            if candidate.formulas is not None:
                projected = family_at_category(candidate, identity, competing_only=competing_only)
                if projected is None:
                    continue
                candidate = projected
            if category_identity(candidate, edition=identity.edition) == unrestricted:
                contributors.append(candidate)
        return self._matching(identity, contributors, requested=True)

    def category(
        self, pool: ScopePool, identity: CategoryIdentity, *, eager: bool = False
    ) -> CategoryCandidates | None:
        """Build one category of `pool` as `scope_categories` would, or None if no candidate qualifies.

        `eager` builds it as a generated category rather than a requested one.
        """
        contributors = pool.contributors(identity.without_restrictions(), eager=eager)
        return self._matching(identity, contributors, requested=not eager)

    def _matching(
        self, identity: CategoryIdentity, contributors: Sequence[CandidateBuild], *, requested: bool
    ) -> CategoryCandidates | None:
        """Build `identity` from the contributors at its base that have its restrictions."""
        values = {tag_id: (operator, value) for tag_id, operator, value in identity.restriction_values}
        items = [
            (candidate, selected)
            for candidate in contributors
            if (
                selected := matching_restrictions(
                    {tag.id: tag for tag in candidate.restrictions}, identity.restriction_ids, values
                )
            )
            is not None
        ]
        return self._make_category(items, identity.edition, requested=requested) if items else None

    def _make_category(
        self,
        items: Sequence[tuple[CandidateBuild, tuple[CandidateTag, ...]]],
        edition: Edition,
        *,
        requested: bool,
    ) -> CategoryCandidates:
        first, restrictions = items[0]
        identity = category_identity(first, edition, restrictions)
        tags = tuple(sorted((*first.types, *restrictions), key=lambda tag: (tag.kind, tag.id)))
        dimensions: tuple[int, ...] = ()
        wiring = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "wiring-placement")
        animated = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "animated")
        components = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "component")
        miscellaneous = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "miscellaneous")
        if isinstance(identity.shape, PatternShape):
            dimensions = identity.shape.opening or ()
            category_text = self._formatter.format_generic(
                None,
                size=identity.shape.size,
                patterns=tuple(tag.title_tag() for tag in first.types),
                wiring=wiring,
                animated=animated,
                components=components,
                miscellaneous=miscellaneous,
            )
        elif first.door is not None:
            category_text = self._formatter.format_door(
                replace(
                    first.door,
                    record_opening=True,
                    wiring_restrictions=wiring,
                    animated_restrictions=animated,
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
            axes = first.door.size.split("x")
            if len(axes) in (2, 3) and all(axis.isdecimal() for axis in axes):
                dimensions = tuple(map(int, axes))
        else:
            assert first.extender is not None
            category_text = self._formatter.format_extender(
                replace(
                    first.extender,
                    wiring_restrictions=wiring,
                    component_restrictions=components,
                    miscellaneous_restrictions=miscellaneous,
                )
            )
            if first.extender.length is not None:
                dimensions = (first.extender.length,)
        if edition == "Bedrock":
            category_text = category_text.for_edition(edition)
        return CategoryCandidates(
            identity=identity,
            tags=tags,
            category_text=category_text,
            candidates=tuple(item[0].candidate for item in items),
            dimensions=dimensions,
            requested=requested,
        )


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
