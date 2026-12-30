"""The records a catalogue build holds, ties or held."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Self

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain import RecordCriterion, RecordRelease, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.regions.openings import WinningSizes
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.versions.domain import Edition, ReleaseRange


@dataclass(frozen=True, slots=True)
class RecordRef:
    """What it takes to name a record and link to it at one release, or all-time when `release` is None."""

    record_id: int
    catalogue_name: CatalogueName
    edition: Edition
    release: RecordRelease | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class MultiSizeRecordRef(RecordRef):
    """A smallest-door record over the many openings in `span`, such as "Smallest 3 high Door"."""

    span: OpeningSpan


@dataclass(frozen=True, slots=True, kw_only=True)
class Holding(RecordRef):
    """A record a build holds, ties or held, listed once across its scopes.

    `all_time`, `aliases` and `releases` are the scopes where the build has this
    result now; a former holding has none. `aliases` names the version aliases whose
    release it holds, such as `up_to_date`. `since` is when its current holding began
    and `until` when a former holding ended, both all-time when the build held it there.
    `retired` means no build competes for the record any more. `release` is the scope a
    link opens: None for all-time, which a build holding it there and a former holding
    use, otherwise the newest release the build holds it in. `headline` marks a record
    the build holds, or held, without a broader one; see `headline_records`.

    `unrestricted_name` leaves out the restrictions, as in "Smallest 5x5 Door", and
    `restrictions` are the terms that narrow it, as the viewer's title baseline words them.
    `category_name` leaves out the criterion, as in "No Observers 5x5 Door".
    """

    criterion: RecordCriterion
    unrestricted_name: CatalogueName
    category_name: CatalogueName
    restrictions: tuple[str, ...] = ()
    all_time: bool = False
    aliases: tuple[str, ...] = ()
    releases: tuple[ReleaseRange, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    retired: bool = False
    headline: bool = False
    build_id: int | None = None
    """The build holding the record, where holdings of several builds are listed together."""

    @property
    def now(self) -> bool:
        """Whether the build holds the record all-time or in the newest release."""
        return self.all_time or RecordVersionShortcut.UP_TO_DATE in self.aliases

    def sort_key(self) -> tuple[object, ...]:
        """Held now, then held in the newest releases, then former; fewer restrictions first."""
        if self.now:
            standing, newest = 0, ()
        elif self.release is not None:
            release = self.release
            standing, newest = 1, (-release.major, -release.minor, -release.patch)
        else:
            standing, newest = 2, ()
        return standing, newest, len(self.restrictions), self.restrictions, self.record_id


@dataclass(frozen=True, slots=True)
class RestrictionGroup:
    """Holdings that differ only in their restrictions, such as each smallest 5x5 door record.

    `holdings` are only the headline ones, since every other one in the group follows from one
    of them. Those held now come first, then those held only in older releases, newest first,
    then former ones; fewer restrictions come first within each.
    """

    name: CatalogueName
    criterion: RecordCriterion
    edition: Edition
    holdings: tuple[Holding, ...]

    @classmethod
    def group(cls, holdings: Iterable[Holding]) -> tuple[Self, ...]:
        """Group the headline `holdings`, ordered by their first one's standing, then name."""
        found: dict[tuple[str, RecordCriterion, Edition], list[Holding]] = defaultdict(list)
        for holding in holdings:
            if holding.headline:
                found[holding.unrestricted_name.inline, holding.criterion, holding.edition].append(holding)
        groups = [
            cls(alike[0].unrestricted_name, criterion, edition, tuple(sorted(alike, key=Holding.sort_key)))
            for (_, criterion, edition), alike in found.items()
        ]
        return tuple(sorted(groups, key=lambda g: (g.holdings[0].sort_key()[0], g.name.inline, g.edition)))


@dataclass(frozen=True, slots=True, kw_only=True)
class MultiSizeHolding(MultiSizeRecordRef):
    """The sizes one door wins in a record over many."""

    regions: tuple[WinningSizes, ...]
    build_id: int


@dataclass(frozen=True, slots=True)
class BuildHoldings:
    held: tuple[Holding, ...] = ()
    former: tuple[Holding, ...] = ()
    tied: tuple[Holding, ...] = ()
    multi_size: tuple[MultiSizeHolding, ...] = ()

    @property
    def groups(self) -> tuple[RestrictionGroup, ...]:
        """The headline records the build holds or held, grouped by what they are without restrictions."""
        return RestrictionGroup.group((*self.held, *self.former))


def headline_records(held: Iterable[tuple[int, str, CategoryIdentity, int | None]]) -> frozenset[int]:
    """Return the records one build holds without holding a broader one, in some scope.

    `held` has a (record ID, criterion, category, scope) row for each scope where the build
    holds the record; a None scope is all-time. Every other record the build holds follows
    from these, because a broader category has every build of a narrower one.
    """
    scopes: dict[tuple[str, int | None, CategoryIdentity], dict[int, CategoryIdentity]] = defaultdict(dict)
    for record_id, criterion, category, scope in held:
        scopes[criterion, scope, category.without_restrictions()][record_id] = category
    headlines: set[int] = set()
    # Most releases share their records with others, so each distinct set is compared once.
    compared: set[frozenset[int]] = set()
    for records in scopes.values():
        if (key := frozenset(records)) in compared:
            continue
        compared.add(key)
        headlines.update(
            record_id
            for record_id, category in records.items()
            if not any(other.is_broader_than(category) for other in records.values())
        )
    return frozenset(headlines)
