"""Plan catalogue records and regional door computation for one edition."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from squid.core.catalogue.domain.titles import TitleSection, TitleToken
from squid.core.errors import DataIntegrityError
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.affected import ScopeCategories, Threshold
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.results import CategoryCandidates
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import family_at_category
from squid.core.records.application.restrictions import (
    matching_restrictions,
    observed_thresholds,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
    serialize_category_value,
)
from squid.core.records.domain import (
    BuildKind,
    DoorCategory,
    ExtenderCategory,
    TitleFormatter,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape, PatternShape
from squid.core.records.domain.models import MaterializationSource
from squid.core.versions.domain import Edition
from squid_i18n import md_tr


@dataclass(frozen=True, slots=True)
class Population:
    """Releases of one edition with the same eligible builds, so every result is the same.

    `releases` is None for all-time. `scopes` lists the catalogue scopes the population
    serves, whose category members are kept: all-time and current or former alias targets.
    """

    releases: frozenset[int] | None
    scopes: tuple[int | None, ...]

    @property
    def version_id(self) -> int | None:
        """The version the population is ranked at, preferring one of its scopes."""
        if self.scopes:
            return self.scopes[0]
        return None if self.releases is None else min(self.releases)


@dataclass(frozen=True, slots=True)
class EditionRecordPlan:
    """Work for one edition.

    Each population ranks the categories in `keys`, or all of its categories when
    `keys` is None in a full batch. `expected_keys` is set by a backstop.
    """

    edition: Edition
    snapshot: RecordSnapshot
    populations: tuple[Population, ...]
    keys: frozenset[CategoryIdentity] | None
    expected_keys: frozenset[CategoryIdentity] | None
    refresh_door_regions: bool

    @property
    def scopes(self) -> tuple[int | None, ...]:
        return tuple(scope for population in self.populations for scope in population.scopes)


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
        return frozenset(self.fixed) | self.requested_bases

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
                if candidate.parameterization is not None:
                    projected = family_at_category(candidate.for_edition(base.edition), base, competing_only=True)
                    if projected is not None:
                        members.append(projected)
                elif candidate.candidate.build_id in fixed:
                    members.append(candidate.for_edition(base.edition))
            found = self._contributors[base] = tuple(members)
        if eager:
            return tuple(sorted(found, key=lambda c: c.parameterization is not None))
        return found


class RecordPlanner:
    def __init__(self, formatter: TitleFormatter, category_limit: int) -> None:
        self._formatter = formatter
        self.category_limit = category_limit

    def plan(self, inputs: RecordSnapshot, edition: Edition) -> EditionRecordPlan:
        """Group releases into populations and find the categories a batch must rank.

        An incremental batch works out the affected categories in every population and
        ranks their union everywhere, so each title is complete across releases.
        """
        snapshot = inputs.for_edition(edition)
        populations = self._populations(snapshot, edition)
        keys: set[CategoryIdentity] | None = None
        expected: set[CategoryIdentity] | None = None
        if not snapshot.full:
            targets = {key for _, key in snapshot.targets}
            keys = set(targets)
            expected = set(targets) if snapshot.expected_builds is not None else None
            for population in populations:
                record_rebuild_checkpoint("planning categories")
                scope = self.scope_categories(snapshot, population.version_id, edition)
                # Prior memberships are stored per version scope.
                for version_id in population.scopes or (population.version_id,):
                    scoped = replace(scope, version_id=version_id)
                    keys |= scoped.affected(snapshot.changed_builds, snapshot.prior)
                    if expected is not None and snapshot.expected_builds is not None:
                        expected |= scoped.affected(snapshot.expected_builds, snapshot.prior)
        return EditionRecordPlan(
            edition=edition,
            snapshot=snapshot,
            populations=populations,
            keys=None if keys is None else frozenset(keys),
            expected_keys=None if expected is None else frozenset(expected),
            refresh_door_regions=snapshot.kind is BuildKind.DOOR and (snapshot.full or bool(snapshot.changed_builds)),
        )

    @staticmethod
    def _populations(snapshot: RecordSnapshot, edition: Edition) -> tuple[Population, ...]:
        members: dict[int, list[int]] = defaultdict(list)
        for source in snapshot.sources:
            for version in source.version_ids:
                if (version in snapshot.bedrock_version_ids) == (edition == "Bedrock"):
                    members[version].append(source.candidate.build_id)
        groups: dict[tuple[int, ...], set[int]] = defaultdict(set)
        for version, ids in members.items():
            groups[tuple(ids)].add(version)
        scopes = [version for version in snapshot.version_ids if version is not None]
        populations = [Population(None, (None,) if None in snapshot.version_ids else ())]
        populations.extend(
            Population(frozenset(releases), tuple(v for v in scopes if v in releases)) for releases in groups.values()
        )
        # A scope without eligible builds still needs its records retired.
        populations.extend(Population(frozenset({v}), (v,)) for v in scopes if v not in members)
        return tuple(populations)

    @staticmethod
    def pool(snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopePool:
        scoped = tuple(c for c in snapshot.sources if version_id is None or version_id in c.version_ids)
        bases = {c.candidate.build_id: category_identity(c, edition) for c in scoped if c.parameterization is None}
        fixed: dict[CategoryIdentity, list[CandidateBuild]] = defaultdict(list)
        for c in scoped:
            if c.parameterization is None:
                fixed[bases[c.candidate.build_id]].append(c)
        families = tuple(c for c in scoped if c.parameterization is not None)
        grouped = {base: tuple(members) for base, members in fixed.items()}
        return ScopePool(edition, scoped, bases, grouped, families, snapshot.requested)

    def scope_categories(self, snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopeCategories:
        """Find every category and its members in one version scope, without resolving records."""
        pool = self.pool(snapshot, version_id, edition)
        # Only observed fixed openings seed eager categories. Explicit requests
        # add individual openings; a family's measured example never seeds one.
        fixed = tuple(c for c in pool.candidates if c.parameterization is None)
        concrete = sorted(pool.concrete)
        projected = tuple(
            projection
            for candidate in pool.candidates
            if candidate.parameterization is not None
            for identity in concrete
            if (projection := family_at_category(candidate, identity, competing_only=True)) is not None
        )
        contributors = (*fixed, *projected)
        categories = self._eager_categories(contributors, edition)
        for identity in snapshot.requested:
            category = self.requested_category(identity, pool.candidates, competing_only=True)
            if category is not None:
                categories[identity] = category
        thresholds: dict[int, frozenset[Threshold]] = {}
        for source in contributors:
            values = frozenset(
                (tag.id, serialize_category_value(tag.assigned_value))
                for tag in source.restrictions
                if tag.assigned_value is not None and tag.record_operator is not None
            )
            if values:
                build_id = source.candidate.build_id
                thresholds[build_id] = thresholds.get(build_id, frozenset()) | values
        return ScopeCategories(
            version_id=version_id,
            categories=categories,
            thresholds=thresholds,
            fixed_categories=pool.bases,
            requested_bases=pool.requested_bases,
        )

    def build_categories(self, pool: ScopePool, build_id: int) -> dict[CategoryIdentity, CategoryCandidates]:
        """Find the categories `scope_categories` would give one build, without planning the rest of the scope.

        Each category comes out with the same members as there. A category's
        thresholds can come from builds outside it, so those are still gathered
        from the whole scope.
        """
        target = next((c for c in pool.candidates if c.candidate.build_id == build_id), None)
        if target is None:
            return {}
        concrete = sorted(pool.concrete)
        if target.parameterization is None:
            targets = [target]
        else:
            targets = [p for i in concrete if (p := family_at_category(target, i, competing_only=True)) is not None]
        valued = {tag.id for t in targets for tag in t.restrictions if tag.assigned_value is not None}
        observed = [c for c in pool.candidates if c.parameterization is None]
        # Families contribute thresholds only when they project onto some size.
        observed.extend(
            c
            for c in pool.families
            if any(tag.id in valued for tag in c.restrictions)
            and any(family_at_category(c, i, competing_only=True) for i in concrete)
        )
        thresholds = observed_thresholds(observed)
        eager = {
            category_identity(t, pool.edition, selected)
            for t in targets
            for selected in restriction_combinations(
                restriction_choice_groups(t, thresholds), max_size=self.category_limit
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

    def _eager_categories(
        self,
        candidates: Sequence[CandidateBuild],
        edition: Edition,
    ) -> dict[CategoryIdentity, CategoryCandidates]:
        """Generate categories from observed restrictions, bounded by category_limit.

        A build can compete in several categories, including the unrestricted one.
        The limit bounds combinations generated here; explicitly requested exact
        categories are added separately so the limit does not hide those results.
        """
        grouped: dict[CategoryIdentity, list[tuple[CandidateBuild, tuple[CandidateTag, ...]]]] = defaultdict(list)
        thresholds = observed_thresholds(candidates)
        for source in candidates:
            choices = restriction_choice_groups(source, thresholds)
            for selected in restriction_combinations(choices, max_size=self.category_limit):
                identity = category_identity(source, edition, selected)
                grouped[identity].append((source, selected))
        return {
            key: self._make_category(items, edition, source=MaterializationSource.EAGER)
            for key, items in grouped.items()
        }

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
            if candidate.parameterization is not None:
                projected = family_at_category(candidate, identity, competing_only=competing_only)
                if projected is None:
                    continue
                candidate = projected
            if category_identity(candidate, edition=identity.edition) == unrestricted:
                contributors.append(candidate)
        return self._matching(identity, contributors, MaterializationSource.PUBLIC_LOOKUP)

    def category(
        self, pool: ScopePool, identity: CategoryIdentity, *, eager: bool = False
    ) -> CategoryCandidates | None:
        """Build one category of `pool` as `scope_categories` would, or None if no candidate qualifies.

        `eager` builds it as a generated category rather than a requested one.
        """
        contributors = pool.contributors(identity.without_restrictions(), eager=eager)
        source = MaterializationSource.EAGER if eager else MaterializationSource.PUBLIC_LOOKUP
        return self._matching(identity, contributors, source)

    def _matching(
        self, identity: CategoryIdentity, contributors: Sequence[CandidateBuild], source: MaterializationSource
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
        return self._make_category(items, identity.edition, source=source) if items else None

    def _make_category(
        self,
        items: Sequence[tuple[CandidateBuild, tuple[CandidateTag, ...]]],
        edition: Edition,
        *,
        source: MaterializationSource,
    ) -> CategoryCandidates:
        first, restrictions = items[0]
        identity = category_identity(first, edition, restrictions)
        tags = tuple(sorted((*first.types, *restrictions), key=lambda tag: (tag.kind, tag.id)))
        dimensions: tuple[int, ...] = ()
        if isinstance(identity.shape, PatternShape):
            shape = identity.shape
            dimensions = shape.opening or ()
            category_text = self._formatter.format_generic(
                "Entrance" if shape.opening else "Utility",
                patterns=tuple(tag.title_tag() for tag in first.types),
                wiring=tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "wiring-placement"),
                animated=tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "animated"),
                components=tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "component"),
                miscellaneous=tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "miscellaneous"),
            )
            if shape.size:
                category_text = replace(
                    category_text, title_tokens=(TitleToken(shape.size, TitleSection.SIZE), *category_text.title_tokens)
                )
        else:
            category = _category_with_restrictions(first, restrictions)
            if isinstance(category, DoorCategory):
                category_text = self._formatter.format_door(category)
                axes = category.size.split("x")
                if len(axes) in (2, 3) and all(axis.isdecimal() for axis in axes):
                    dimensions = tuple(map(int, axes))
            else:
                category_text = self._formatter.format_extender(category)
                if category.length is not None:
                    dimensions = (category.length,)
        if edition == "Bedrock":
            category_text = replace(
                category_text,
                subtitle_tokens=(*category_text.subtitle_tokens, TitleToken("Bedrock", TitleSection.MISCELLANEOUS)),
            )
        return CategoryCandidates(
            identity=identity,
            tags=tags,
            category_text=category_text,
            candidates=tuple(item[0].candidate for item in items),
            dimensions=dimensions,
            source=source,
        )


def category_identity(
    source: CandidateBuild, edition: Edition, restrictions: Sequence[CandidateTag] = ()
) -> CategoryIdentity:
    """The category `source` competes in with `restrictions` chosen from its own."""
    type_ids = tuple(sorted(tag.id for tag in source.types))
    if source.kind in (BuildKind.ENTRANCE, BuildKind.UTILITY):
        shape = PatternShape(type_ids, source.door_opening)
    elif source.door is not None:
        shape = DoorShape(source.door.size, source.door.orientation, type_ids)
    elif source.extender is not None:
        extender = source.extender
        shape = ExtenderShape(
            extender.length,
            extender.orientation,
            type_ids,
            # Untyped extenders keep their legacy type name, or Regular, in the identity.
            () if type_ids else tuple(name for name in extender.types if isinstance(name, str)) or ("Regular",),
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


def _category_with_restrictions(
    source: CandidateBuild,
    restrictions: Sequence[CandidateTag],
) -> DoorCategory | ExtenderCategory:
    wiring = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "wiring-placement")
    animated = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "animated")
    components = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "component")
    miscellaneous = tuple(tag.title_tag() for tag in restrictions if tag.restriction_type == "miscellaneous")
    if source.door is not None:
        return replace(
            source.door,
            record_opening=True,
            wiring_restrictions=wiring,
            animated_restrictions=animated,
            component_restrictions=components,
            miscellaneous_restrictions=miscellaneous,
        )
    if source.extender is not None:
        return replace(
            source.extender,
            wiring_restrictions=wiring,
            component_restrictions=components,
            miscellaneous_restrictions=miscellaneous,
        )
    build_id = source.candidate.build_id
    raise DataIntegrityError(
        md_tr(
            t"records-candidate-no-typed = Candidate {build_id!s} has no typed category facts.",
        )
    )
