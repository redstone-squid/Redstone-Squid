"""The record titles associated with a catalogue build."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain import RecordCriterion, RecordRelease
from squid.core.records.domain.categories import CategoryIdentity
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
    marks a title the build holds without holding a broader one; see `headline_titles`.
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    edition: Edition
    all_time: bool = False
    aliases: tuple[str, ...] = ()
    releases: tuple[ReleaseRange, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    retired: bool = False
    release: RecordRelease | None = None
    headline: bool = False


@dataclass(frozen=True, slots=True)
class BuildRecords:
    held: tuple[BuildTitle, ...] = ()
    former: tuple[BuildTitle, ...] = ()
    tied: tuple[BuildTitle, ...] = ()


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
