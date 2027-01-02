"""Plan catalogue records and regional door computation for one edition."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.affected import ScopeChanges
from squid.core.records.application.computation.brackets import (
    CategoryMembers,
    EditionBuilds,
    ScopePool,
    unrestricted_entries,
)
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.results import CategoryCandidates
from squid.core.records.application.computation.snapshots import LiveGroup, RecordSnapshot
from squid.core.records.application.doors.categories import family_at_category
from squid.core.records.application.restrictions import (
    decisive_combinations,
    restriction_choice_groups,
)
from squid.core.records.domain import TitleFormatter
from squid.core.records.domain.categories import CategoryIdentity, FlightShape, PatternShape
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class ReleaseGroup:
    """Releases of one edition with the same eligible builds, so every result is the same.

    `releases` is None for all-time. `scopes` lists the catalogue scopes the release group
    serves, whose category members are kept: all-time and current or former alias targets.
    """

    releases: frozenset[int] | None
    scopes: tuple[int | None, ...]
    pool: ScopePool


@dataclass(frozen=True, slots=True)
class EditionRecordPlan:
    """Work for one edition.

    Each release group ranks the categories in `keys`, or all of its categories when
    `keys` is None in a full batch. `expected_keys` is set by an audit.
    """

    edition: Edition
    snapshot: RecordSnapshot
    builds: EditionBuilds
    release_groups: tuple[ReleaseGroup, ...]
    keys: frozenset[CategoryIdentity] | None
    expected_keys: frozenset[CategoryIdentity] | None
    multi_size_scopes: tuple[int | None, ...]
    """All-time and the current release when the batch recomputes multi-size records, otherwise empty."""

    @property
    def scopes(self) -> tuple[int | None, ...]:
        return tuple(scope for release_group in self.release_groups for scope in release_group.scopes)

    def contests(self, *, max_size: int) -> Iterator[Contest]:
        """Yield each category to rank, once for each distinct set of builds that release groups have in it."""
        keys_at: dict[CategoryIdentity, list[CategoryIdentity]] | None = None
        if self.keys is not None:
            keys_at = defaultdict(list)
            for key in self.keys:
                keys_at[key.without_restrictions()].append(key)
        for base in sorted(
            {base for group in self.release_groups for base in group.pool.sizes} if keys_at is None else keys_at
        ):
            # Most release groups have the same builds at this size.
            alike: dict[tuple[int, object], list[ReleaseGroup]] = defaultdict(list)
            for group in self.release_groups:
                if base in group.pool.sizes:
                    bracket = group.pool.bracket(base)
                    alike[id(bracket), bracket.limits_within(group.pool.limits)].append(group)
            contests: dict[tuple[CategoryIdentity, tuple[int, ...]], Contest] = {}
            for groups in alike.values():
                pool = groups[0].pool
                if keys_at is None:
                    entered: Iterable[CategoryMembers] = pool.categories_at(base, max_size=max_size).values()
                else:
                    entered = filter(None, (pool.find(key, max_size=max_size) for key in keys_at[base]))
                for members in entered:
                    ids = tuple(build.candidate.build_id for build in members.builds)
                    contest = contests.setdefault((members.identity, ids), Contest(members, []))
                    contest.release_groups.extend(groups)
            yield from contests.values()


@dataclass(frozen=True, slots=True)
class Contest:
    """One category's builds, and the release groups where exactly these compete."""

    members: CategoryMembers
    release_groups: list[ReleaseGroup]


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
        builds = EditionBuilds(snapshot.sources, edition, snapshot.requested)
        release_groups = self._release_groups(snapshot, builds)
        keys: set[CategoryIdentity] | None = None
        expected: set[CategoryIdentity] | None = None
        if not snapshot.full:
            keys = {key for _, key in snapshot.targets}
            expected = set(keys) if snapshot.expected_builds is not None else None
            for changed, affected in ((snapshot.changed_builds, keys), (snapshot.expected_builds, expected)):
                if changed is not None and affected is not None:
                    affected.update(
                        key
                        for build_id in changed
                        for version_id, key in snapshot.prior.memberships.get(build_id, ())
                        if version_id in snapshot.version_ids
                    )
            groups: dict[int | None, list[LiveGroup]] = defaultdict(list)
            for group in snapshot.prior.live_groups:
                for version_id in group.scopes:
                    groups[version_id].append(group)
            live: dict[int | None, list[CategoryIdentity]] = defaultdict(list)
            for version_id, key in snapshot.prior.live:
                live[version_id].append(key)
            for release_group in release_groups:
                record_rebuild_checkpoint("planning categories")
                # Published categories are stored per version scope. Other releases have none.
                for published, named in [(groups[v], live[v]) for v in release_group.scopes] or [([], [])]:
                    changes = ScopeChanges(release_group.pool, published, named, max_size=self.category_limit)
                    keys |= changes.affected(snapshot.changed_builds)
                    if expected is not None and snapshot.expected_builds is not None:
                        expected |= changes.affected(snapshot.expected_builds)
        pin = snapshot.bedrock_pin if edition == "Bedrock" else snapshot.java_pin
        compares_sizes = snapshot.kind is BuildKind.DOOR and (snapshot.full or bool(snapshot.changed_builds))
        return EditionRecordPlan(
            edition=edition,
            snapshot=snapshot,
            builds=builds,
            release_groups=release_groups,
            keys=None if keys is None else frozenset(keys),
            expected_keys=None if expected is None else frozenset(expected),
            multi_size_scopes=(None, *(() if pin is None else (pin,))) if compares_sizes else (),
        )

    @staticmethod
    def _release_groups(snapshot: RecordSnapshot, builds: EditionBuilds) -> tuple[ReleaseGroup, ...]:
        members: dict[int, list[int]] = defaultdict(list)
        for source in snapshot.sources:
            for version in source.version_ids:
                if (version in snapshot.bedrock_version_ids) == (builds.edition == "Bedrock"):
                    members[version].append(source.candidate.build_id)
        groups: dict[tuple[int, ...], set[int]] = defaultdict(set)
        for version, ids in members.items():
            groups[tuple(ids)].add(version)
        scopes = [version for version in snapshot.version_ids if version is not None]
        # A scope without eligible builds still needs its records retired.
        releases = [frozenset(alike) for alike in groups.values()] + [
            frozenset({v}) for v in scopes if v not in members
        ]
        return (
            ReleaseGroup(None, (None,) if None in snapshot.version_ids else (), builds.scope(None)),
            *(
                ReleaseGroup(alike, tuple(v for v in scopes if v in alike), builds.scope(min(alike)))
                for alike in releases
            ),
        )

    def build_categories(
        self, pool: ScopePool, build_id: int, *, decisive: bool = False, other: CandidateBuild | None = None
    ) -> dict[CategoryIdentity, CategoryCandidates]:
        """Find the categories one build is in, without working out the rest of the scope.

        Each category comes out as in the whole scope, whose builds still supply the limits.

        `decisive` leaves out categories with the same competitors as a broader one,
        whose results are the same. `other` is the build before or after an edit. It counts as
        a competitor, so categories only one of the two enters stay.
        """
        target = next((build for build in pool.builds if build.candidate.build_id == build_id), None)
        if target is None:
            return {}
        limits = pool.limits
        categories: dict[CategoryIdentity, CategoryCandidates] = {}
        for bracket in pool.brackets_of(target):
            if decisive:
                rivals = [build for build in bracket.builds if build.candidate.build_id != build_id]
                if other is not None and (at_size := self._at_size(other, bracket.base)) is not None:
                    rivals.append(at_size)
                found = map(
                    bracket.members,
                    decisive_combinations(
                        restriction_choice_groups(target, limits),
                        rivals,
                        kind=target.kind,
                        max_size=self.category_limit,
                    ),
                )
            else:
                found = bracket.categories(limits, max_size=self.category_limit, entrants=(target,))
            categories.update((members.identity, self.make_category(members, requested=False)) for members in found)
            categories.update(
                (members.identity, self.make_category(members, requested=True))
                for members in pool.requested_at(bracket.base)
                if any(build.candidate.build_id == build_id for build in members.builds)
            )
        return dict(sorted(categories.items()))

    @staticmethod
    def _at_size(build: CandidateBuild, base: CategoryIdentity) -> CandidateBuild | None:
        if build.formulas is not None:
            return family_at_category(build, base)
        return unrestricted_entries(build, base.edition).get(base)

    def category(self, pool: ScopePool, identity: CategoryIdentity) -> CategoryCandidates | None:
        """Build one exact category as a requested one, or None if no build qualifies."""
        members = pool.bracket(identity.without_restrictions()).category(identity)
        return None if members is None else self.make_category(members, requested=True)

    def make_category(self, members: CategoryMembers, *, requested: bool) -> CategoryCandidates:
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
        elif isinstance(identity.shape, FlightShape):
            category_text = self._formatter.format_generic(
                "Flying Machine",
                orientation=identity.shape.orientation,
                patterns=(),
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
            builds=members.builds,
            dimensions=dimensions,
            requested=requested,
        )
