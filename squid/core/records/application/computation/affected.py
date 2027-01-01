"""Find the categories a set of build changes can affect.

A record depends only on its category's members. A change to build *b* can
therefore alter the categories *b* belongs to now, and those it belonged to
before. The membership index supplies the latter.

Two kinds of category can change without *b* in them. Limits such as
"at most 4 wide" come from values that builds in the scope actually have, and
families project onto the fixed sizes that fixed doors make concrete. When *b*
adds or removes the only source of a limit or a size, every category at
that limit or size appears or disappears, at any size and with any other
restrictions, including ones *b* is not in.

To notice that, compare what is observed now with what was observed before.
"Before" is what the unchanged builds contribute plus every limit and size
in a live category: a published category exists only while its limit
and size are observed. A limit that only *b* had and no live category
used has nothing to retire, so leaving it out of "before" at worst recomputes
categories that come out unchanged.
"""

from collections.abc import Collection, Iterable, Iterator

from squid.core.records.application.candidates import CandidateBuild, serialize_category_value
from squid.core.records.application.computation.brackets import CategoryMembers, ScopePool, unrestricted_entries
from squid.core.records.application.computation.snapshots import Limit, LiveGroup
from squid.core.records.domain.categories import CategoryIdentity, CategoryShape
from squid.core.versions.domain import Edition


class ScopeChanges:
    """What a batch of changed builds can affect in one pool of builds.

    `groups` and `live` hold the scope's published categories as in `PriorPublication`, and
    are empty for releases outside every catalogue scope.
    """

    def __init__(
        self, pool: ScopePool, groups: Iterable[LiveGroup], live: Collection[CategoryIdentity], *, max_size: int
    ) -> None:
        self._pool = pool
        self._live = live
        self._max_size = max_size
        self._limits = [(b.candidate.build_id, values) for b in pool.limiting_builds() if (values := _limits_of(b))]
        self._live_limits: set[Limit] = set()
        self._live_shapes: set[CategoryShape] = set()
        for group in groups:
            self._live_limits |= group.limits
            self._live_shapes.add(group.shape)

    def affected(self, changed: frozenset[int]) -> set[CategoryIdentity]:
        """Return the affected categories, apart from those the changed builds used to be in.

        The result can include categories that no longer exist; their records retire.
        """
        if not changed:
            return set()
        pool = self._pool
        found: set[CategoryIdentity] = set()
        for build in pool.builds:
            if build.candidate.build_id in changed:
                for bracket in pool.brackets_of(build):
                    found.update(
                        m.identity for m in bracket.categories(pool.limits, max_size=self._max_size, entrants=(build,))
                    )
                    found.update(m.identity for m in pool.requested_at(bracket.base) if _has(m, build))

        limits_now = {value for _, values in self._limits for value in values}
        limits_before = {value for id_, values in self._limits if id_ not in changed for value in values}
        touched_limits = limits_now ^ (limits_before | self._live_limits)
        shapes_now = {base.shape for base in pool.sizes}
        touched_shapes = shapes_now ^ (pool.shapes_without(changed) | self._live_shapes)
        if touched_shapes:
            found.update(key for key in self._live if key.shape in touched_shapes)
            for base in pool.sizes:
                if base.shape in touched_shapes:
                    found.update(pool.categories_at(base, max_size=self._max_size))
        if touched_limits:
            found.update(key for key in self._live if _asks_for(key, touched_limits))
            found.update(
                key
                for key in self._categories_limiting({tag_id for tag_id, _ in touched_limits})
                if _asks_for(key, touched_limits)
            )
        return found

    def _categories_limiting(self, tag_ids: set[int]) -> Iterator[CategoryIdentity]:
        """Yield the categories at every size that builds with one of these restrictions enter."""
        pool = self._pool
        for base in pool.sizes:
            bracket = pool.bracket(base)
            entrants = [b for b in bracket.builds if any(tag.id in tag_ids for tag in b.restrictions)]
            for members in bracket.categories(pool.limits, max_size=self._max_size, entrants=entrants):
                yield members.identity
            for members in pool.requested_at(base):
                yield members.identity


def unheld_groups(groups: Iterable[LiveGroup], sources: Iterable[CandidateBuild]) -> list[LiveGroup]:
    """The groups with a size or limit that no fixed build has in one of their scopes.

    These include every published category that `ScopeChanges` can find affected only because
    its size or limit is gone. A few may still be at a requested size, or have an expandable
    door's limit, which `ScopeChanges` then leaves alone.
    """
    groups = list(groups)
    scopes = {scope for group in groups for scope in group.scopes}
    shapes: set[tuple[Edition, int | None, CategoryShape]] = set()
    limits: set[tuple[Edition, int | None, Limit]] = set()
    for source in sources:
        if source.formulas is not None:
            continue
        for edition in source.editions:
            build = source.for_edition(edition)
            entered, values = [base.shape for base in unrestricted_entries(build, edition)], _limits_of(build)
            for scope in scopes:
                if scope is None or scope in build.version_ids:
                    shapes.update((edition, scope, shape) for shape in entered)
                    limits.update((edition, scope, limit) for limit in values)
    return [
        group
        for group in groups
        if any(
            (group.edition, scope, group.shape) not in shapes
            or any((group.edition, scope, limit) not in limits for limit in group.limits)
            for scope in group.scopes
        )
    ]


def _limits_of(build: CandidateBuild) -> frozenset[Limit]:
    return frozenset(
        (tag.id, serialize_category_value(tag.assigned_value))
        for tag in build.restrictions
        if tag.assigned_value is not None and tag.record_operator is not None
    )


def _asks_for(category: CategoryIdentity, limits: set[Limit]) -> bool:
    return any((tag_id, value) in limits for tag_id, _, value in category.restriction_values)


def _has(members: CategoryMembers, build: CandidateBuild) -> bool:
    return any(member.candidate.build_id == build.candidate.build_id for member in members.builds)
