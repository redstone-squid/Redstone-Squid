"""Restriction and pattern names that matched no approved official tag.

Submitters, editors, and inference name restrictions and patterns in free text. Saving a build
resolves those names into tag assignments (`squid.core.builds.application.tags`). A name that
matches no approved official tag, or matches more than one, cannot become an assignment. The
build keeps it as an unresolved name instead of dropping it, so a bad inference or an unknown
term stays visible to reviewers and in titles.

Each save retries the build's unresolved names, so a name stops being unresolved once an official
tag for it exists. The implicit location and direction defaults are omitted.

They are stored in `build_unresolved_tags` and read through `Build.unresolved`.
"""

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Literal, Self, get_args

from .models import BuildCategory

type RestrictionField = Literal[
    "wiring_placement_restrictions",
    "animated_restrictions",
    "component_restrictions",
    "miscellaneous_restrictions",
]
"""A build's restriction list, which also groups its unresolved restriction names."""

type UnresolvedTagKind = Literal["restriction", "pattern", "showcase"]

type UnresolvedEntry = tuple[UnresolvedTagKind, RestrictionField | None, str]
"""An unresolved name with its kind; only a restriction has a field."""

RESTRICTION_FIELDS: tuple[RestrictionField, ...] = get_args(RestrictionField.__value__)
RESTRICTION_FIELD_BY_TYPE: dict[str, RestrictionField] = {
    "wiring-placement": "wiring_placement_restrictions",
    "animated": "animated_restrictions",
    "component": "component_restrictions",
    "miscellaneous": "miscellaneous_restrictions",
}
"""The restriction list that holds each restriction type's tags."""

REGULAR_PATTERN = "Regular"
REGULAR_CATEGORIES = frozenset({BuildCategory.DOOR, BuildCategory.EXTENDER})
"""Categories whose builds get the Regular pattern when they are saved without one."""

IMPLICIT_RESTRICTION_KEYS = frozenset({"locational", "directional"})
_IMPLICIT_RESTRICTION_NAMES = IMPLICIT_RESTRICTION_KEYS | {"loc", "dir"}


def normalize_tag_name(value: str) -> str:
    """Collapse case and internal whitespace the way tag resolution matches names."""
    return " ".join(value.casefold().split())


@dataclass(frozen=True, slots=True)
class UnresolvedTags:
    """A build's unresolved restriction, pattern and showcase tag names, in the order first seen.

    Names are unique by `normalize_tag_name`: adding "Hidden  Wiring" to a set holding "hidden
    wiring" keeps the existing spelling. A restriction name belongs to one field; the first field
    it was seen under wins.
    """

    restrictions: tuple[tuple[RestrictionField, str], ...] = ()
    patterns: tuple[str, ...] = ()
    showcase: tuple[str, ...] = ()
    """Showcase tags a submitter proposed, which wait for staff to approve a tag of that name."""

    @classmethod
    def from_entries(cls, entries: Iterable[UnresolvedEntry]) -> Self:
        """Rebuild the names from `entries`."""
        entries = tuple(entries)
        return cls(
            restrictions=tuple((field_name, name) for _, field_name, name in entries if field_name is not None),
            patterns=tuple(name for kind, _, name in entries if kind == "pattern"),
            showcase=tuple(name for kind, _, name in entries if kind == "showcase"),
        )

    @classmethod
    def from_history(cls, info: Mapping[str, Any]) -> Self:
        """Read the names from the `extra_info` of a build history snapshot."""
        restrictions: Mapping[RestrictionField, list[str]] = info.get("unknown_restrictions", {})
        return cls().add(
            restrictions=[(field_name, name) for field_name, names in restrictions.items() for name in names],
            patterns=info.get("unknown_patterns", ()),
            showcase=info.get("unknown_showcase_tags", ()),
        )

    def entries(self) -> Iterator[UnresolvedEntry]:
        """Yield each name with its kind and, for a restriction, its field."""
        for field_name, name in self.restrictions:
            yield "restriction", field_name, name
        for name in self.patterns:
            yield "pattern", None, name
        for name in self.showcase:
            yield "showcase", None, name

    def add(
        self,
        *,
        restrictions: Iterable[tuple[RestrictionField, str]] = (),
        patterns: Iterable[str] = (),
        showcase: Iterable[str] = (),
    ) -> Self:
        """Return these names followed by any new ones; names already present keep their place."""
        return type(self)(
            restrictions=tuple(
                item
                for item in _unique([*self.restrictions, *restrictions], key=lambda item: item[1])
                if normalize_tag_name(item[1]) not in _IMPLICIT_RESTRICTION_NAMES
            ),
            patterns=tuple(_unique([*self.patterns, *patterns], key=lambda name: name)),
            showcase=tuple(_unique([*self.showcase, *showcase], key=lambda name: name)),
        )

    def retain(self, *, restrictions: frozenset[str], patterns: frozenset[str]) -> Self:
        """Keep only the restriction and pattern names whose normalized form appears in the given sets.

        Showcase names are kept: restriction and pattern resolution does not look at them.
        """
        return type(self)(
            restrictions=tuple(item for item in self.restrictions if normalize_tag_name(item[1]) in restrictions),
            patterns=tuple(name for name in self.patterns if normalize_tag_name(name) in patterns),
            showcase=self.showcase,
        )

    def names(self) -> tuple[str, ...]:
        """Every unresolved name: restrictions, then patterns, then showcase tags."""
        return tuple(dict.fromkeys((*self.restriction_names(), *self.patterns, *self.showcase)))

    def restriction_names(self, field_name: RestrictionField | None = None) -> tuple[str, ...]:
        """Return the unresolved restriction names in one field, or in every field when it is None."""
        return tuple(name for owner, name in self.restrictions if field_name is None or owner == field_name)


def _unique[T](items: Iterable[T], *, key: Callable[[T], str]) -> list[T]:
    seen: set[str] = set()
    unique: list[T] = []
    for item in items:
        normalized = normalize_tag_name(key(item))
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique.append(item)
    return unique
