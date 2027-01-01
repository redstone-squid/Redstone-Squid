"""Plan catalogue records and regional door computation for one edition."""

from collections import defaultdict
from dataclasses import dataclass, replace

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.candidates import CandidateBuild, serialize_category_value
from squid.core.records.application.computation.affected import ScopeCategories
from squid.core.records.application.computation.brackets import CategoryMembers, ScopePool, category_identity
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.results import CategoryCandidates, CategoryTable
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.categories import family_at_category
from squid.core.records.application.restrictions import (
    decisive_combinations,
    observed_limits,
    restriction_choice_groups,
)
from squid.core.records.domain import TitleFormatter
from squid.core.records.domain.categories import CategoryIdentity, PatternShape
from squid.core.versions.domain import Edition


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
    multi_size_scopes: tuple[int | None, ...]
    """All-time and the current release when the batch recomputes multi-size records, otherwise empty."""

    @property
    def scopes(self) -> tuple[int | None, ...]:
        return tuple(scope for release_group in self.release_groups for scope in release_group.scopes)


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
        pin = snapshot.bedrock_pin if edition == "Bedrock" else snapshot.java_pin
        compares_sizes = snapshot.kind is BuildKind.DOOR and (snapshot.full or bool(snapshot.changed_builds))
        return EditionRecordPlan(
            edition=edition,
            snapshot=snapshot,
            release_groups=release_groups,
            keys=None if keys is None else frozenset(keys),
            expected_keys=None if expected is None else frozenset(expected),
            multi_size_scopes=(None, *(() if pin is None else (pin,))) if compares_sizes else (),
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

    def scope_categories(self, snapshot: RecordSnapshot, version_id: int | None, edition: Edition) -> ScopeCategories:
        """Find every category and its members in one version scope, without resolving records."""
        pool = ScopePool.from_snapshot(snapshot, version_id, edition)
        builds = tuple(pool.sized_builds())
        limits = observed_limits(builds)
        categories = CategoryTable(
            {
                members.identity: members
                for base in pool.sizes
                for members in pool.bracket(base).categories(limits, max_size=self.category_limit)
            },
            lambda members: self._make_category(members, requested=False),
        )
        for identity in snapshot.requested:
            if (category := self.category(pool, identity)) is not None:
                categories.add(category)
        observed = {
            build.candidate.build_id: frozenset(
                (tag.id, serialize_category_value(tag.assigned_value))
                for tag in build.restrictions
                if tag.assigned_value is not None and tag.record_operator is not None
            )
            for build in builds
        }
        return ScopeCategories(
            version_id=version_id,
            categories=categories,
            limits={build_id: values for build_id, values in observed.items() if values},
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
        target = next((build for build in pool.builds if build.candidate.build_id == build_id), None)
        if target is None:
            return {}
        valued = frozenset(tag.id for tag in target.restrictions if tag.assigned_value is not None)
        limits = observed_limits(tuple(pool.sized_builds(valued)))
        categories: dict[CategoryIdentity, CategoryCandidates] = {}
        for bracket in pool.brackets_of(target):
            if decisive:
                rivals = [build for build in bracket.builds if build.candidate.build_id != build_id]
                if other is not None and (at_size := self._at_size(other, bracket.base)) is not None:
                    rivals.append(at_size)
                found = map(
                    bracket.members,
                    decisive_combinations(
                        restriction_choice_groups(target, limits), rivals, max_size=self.category_limit
                    ),
                )
            else:
                found = bracket.categories(limits, max_size=self.category_limit, entrants=(target,))
            categories.update((members.identity, self._make_category(members, requested=False)) for members in found)
            for identity in pool.requested:
                if identity.without_restrictions() != bracket.base:
                    continue
                category = self.category(pool, identity)
                if category and any(candidate.build_id == build_id for candidate in category.candidates):
                    categories[identity] = category
        return dict(sorted(categories.items()))

    @staticmethod
    def _at_size(build: CandidateBuild, base: CategoryIdentity) -> CandidateBuild | None:
        if build.formulas is not None:
            return family_at_category(build, base)
        return build if category_identity(build, base.edition) == base else None

    def category(self, pool: ScopePool, identity: CategoryIdentity) -> CategoryCandidates | None:
        """Build one exact category as a requested one, or None if no build qualifies."""
        members = pool.bracket(identity.without_restrictions()).category(identity)
        return None if members is None else self._make_category(members, requested=True)

    def _make_category(self, members: CategoryMembers, *, requested: bool) -> CategoryCandidates:
        first, restrictions = members.builds[0], members.restrictions
        identity, edition = members.identity, members.identity.edition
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
            candidates=tuple(build.candidate for build in members.builds),
            dimensions=dimensions,
            requested=requested,
        )
