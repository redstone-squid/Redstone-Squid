"""The record titles associated with a catalogue build."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Self

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain import RecordCriterion, RecordRelease, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.versions.domain import Edition, ReleaseRange


@dataclass(frozen=True, slots=True)
class BuildTitle:
    """A title a build holds, ties or held, listed once across its scopes.

    `all_time`, `aliases` and `releases` are the scopes where the build has this
    result now; a former title has none. `aliases` names the version aliases whose
    release it holds, such as `up_to_date`. `since` is when its current holding began
    and `until` when a former holding ended, both all-time when the build held it there.
    `retired` means no build competes for the title any more. `release` is the scope a
    link to the title opens: None for all-time, which a build holding it there and a
    former title use, otherwise the newest release the build holds it in. `headline`
    marks a title the build holds, or held, without a broader one; see `headline_titles`.

    `family` names the title without its restrictions, such as "Smallest 5x5 Door", and
    `restrictions` are the terms that narrow it, as the viewer's title baseline words them.
    `category` names the title without its criterion, such as "No Observers 5x5 Door".
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    edition: Edition
    family: CatalogueName
    category: CatalogueName
    restrictions: tuple[str, ...] = ()
    all_time: bool = False
    aliases: tuple[str, ...] = ()
    releases: tuple[ReleaseRange, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    retired: bool = False
    release: RecordRelease | None = None
    headline: bool = False
    build_id: int | None = None
    """The build holding the title, where titles of several builds are listed together."""

    @property
    def now(self) -> bool:
        """Whether the build holds the title all-time or in the newest release."""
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
class RecordFamily:
    """Titles that differ only in their restrictions, such as each smallest 5x5 door record.

    `titles` are only the headline ones, since every other title of the family follows from one
    of them. Titles held now come first, then those held only in older releases, newest first,
    then former ones; fewer restrictions come first within each.
    """

    name: CatalogueName
    criterion: RecordCriterion
    edition: Edition
    titles: tuple[BuildTitle, ...]

    @classmethod
    def group(cls, titles: Iterable[BuildTitle]) -> tuple[Self, ...]:
        """Group the headline `titles` into families, ordered by their first title's standing, then name."""
        found: dict[tuple[str, RecordCriterion, Edition], list[BuildTitle]] = defaultdict(list)
        for title in titles:
            if title.headline:
                found[title.family.inline, title.criterion, title.edition].append(title)
        families = [
            cls(group[0].family, criterion, edition, tuple(sorted(group, key=BuildTitle.sort_key)))
            for (_, criterion, edition), group in found.items()
        ]
        return tuple(sorted(families, key=lambda f: (f.titles[0].sort_key()[0], f.name.inline, f.edition)))


@dataclass(frozen=True, slots=True)
class BuildSpan:
    """The sizes a door wins in a record that covers many, such as "Smallest 3 high Door".

    `release` is None for all-time.
    """

    record_id: int
    catalogue_name: CatalogueName
    edition: Edition
    release: RecordRelease | None
    span: OpeningSpan
    regions: tuple[DoorWinningRegion, ...]
    build_id: int


@dataclass(frozen=True, slots=True)
class BuildRecords:
    held: tuple[BuildTitle, ...] = ()
    former: tuple[BuildTitle, ...] = ()
    tied: tuple[BuildTitle, ...] = ()
    spans: tuple[BuildSpan, ...] = ()

    @property
    def families(self) -> tuple[RecordFamily, ...]:
        """The headline titles the build holds or held, by family."""
        return RecordFamily.group((*self.held, *self.former))


def headline_titles(held: Iterable[tuple[int, str, CategoryIdentity, int | None]]) -> frozenset[int]:
    """Return the titles one build holds without holding a broader one, in some scope.

    `held` has a (title ID, criterion, category, scope) row for each scope where the build
    holds the title; a None scope is all-time. Every other title the build holds follows
    from these, because a broader category has every build of a narrower one.
    """
    scopes: dict[tuple[str, int | None, CategoryIdentity], dict[int, CategoryIdentity]] = defaultdict(dict)
    for title_id, criterion, category, scope in held:
        scopes[criterion, scope, category.without_restrictions()][title_id] = category
    headlines: set[int] = set()
    # Most releases share their titles with others, so each distinct set is compared once.
    compared: set[frozenset[int]] = set()
    for titles in scopes.values():
        if (key := frozenset(titles)) in compared:
            continue
        compared.add(key)
        headlines.update(
            title_id
            for title_id, category in titles.items()
            if not any(other.is_broader_than(category) for other in titles.values())
        )
    return frozenset(headlines)
