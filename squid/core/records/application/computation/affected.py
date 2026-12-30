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

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from squid.core.records.application.computation.results import CategoryTable
from squid.core.records.application.computation.snapshots import PriorPublication
from squid.core.records.domain.categories import CategoryIdentity

type Limit = tuple[int, str]
"""A restriction tag ID and a serialized value some build in the scope has."""


@dataclass(frozen=True, slots=True)
class ScopeCategories:
    """Every category in one version scope, and where its limits and sizes came from.

    `limits` maps each build that contributes limits to the values it
    contributes. Families contribute only when they project onto some size.
    `fixed_categories` maps each fixed build to its unrestricted category.
    """

    version_id: int | None
    categories: CategoryTable
    limits: Mapping[int, frozenset[Limit]]
    fixed_categories: Mapping[int, CategoryIdentity]
    requested_bases: frozenset[CategoryIdentity]

    def affected(self, changed: frozenset[int], prior: PriorPublication) -> frozenset[CategoryIdentity]:
        """Return the categories in this scope that changes to `changed` can affect.

        The result can include categories that no longer exist; their records retire.
        """
        if not changed:
            return frozenset()
        live = {category for version, category in prior.live if version == self.version_id}
        affected = {
            key
            for build_id in changed
            for version, key in prior.memberships.get(build_id, ())
            if version == self.version_id
        }
        affected.update(
            key for key in self.categories if any(build_id in changed for build_id in self.categories.build_ids(key))
        )

        limits_now = _union(self.limits.values())
        limits_before = _union(values for build_id, values in self.limits.items() if build_id not in changed)
        limits_before |= {_limit(value) for identity in live for value in identity.restriction_values}
        touched_limits = limits_now ^ limits_before

        bases_now = set(self.fixed_categories.values()) | self.requested_bases
        bases_before = {key for build_id, key in self.fixed_categories.items() if build_id not in changed}
        bases_before |= self.requested_bases | {identity.without_restrictions() for identity in live}
        touched_bases = bases_now ^ bases_before

        if touched_limits or touched_bases:
            for identity in self.categories.keys() | live:
                if identity.without_restrictions() in touched_bases or any(
                    _limit(value) in touched_limits for value in identity.restriction_values
                ):
                    affected.add(identity)
        return frozenset(affected)


def _limit(value: tuple[int, str, str]) -> Limit:
    tag_id, _operator, serialized = value
    return tag_id, serialized


def _union[T](sets: Iterable[frozenset[T]]) -> set[T]:
    result: set[T] = set()
    for values in sets:
        result |= values
    return result
