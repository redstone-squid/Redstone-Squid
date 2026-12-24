"""Restriction and pattern names that matched no approved official tag.

Submitters, editors, and inference name restrictions and patterns in free text. Saving a build
resolves those names into tag assignments (`squid.core.builds.application.tags`). A name that
matches no approved official tag, or matches more than one, cannot become an assignment. The
build keeps it as an unresolved name instead of dropping it, so a bad inference or an unknown
term stays visible to reviewers and in titles.

Each save retries the build's unresolved names, so a name stops being unresolved once an official
tag for it exists. The implicit location and direction defaults are omitted.

Unresolved names are stored in the build's `extra_info` JSON under `unknown_restrictions` (names
grouped by restriction field) and `unknown_patterns`. `UnresolvedTags` is the only code that
reads or writes those keys.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal, Self, cast, get_args

from squid.core.errors import DataIntegrityError

from .models import BuildCategory, Info, UnknownRestrictions

type RestrictionField = Literal[
    "wiring_placement_restrictions",
    "animated_restrictions",
    "component_restrictions",
    "miscellaneous_restrictions",
]
"""A build's restriction list, which also groups its unresolved restriction names."""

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
    def read(cls, info: Info) -> Self:
        """Decode the unresolved names stored in a build's `extra_info`.

        Raises:
            DataIntegrityError: The stored value is not a mapping of known restriction fields to
                lists of strings, or the patterns are not a list of strings.
        """
        stored_restrictions: object = info.get("unknown_restrictions", {})
        stored_patterns: object = info.get("unknown_patterns", [])
        if not isinstance(stored_restrictions, dict) or not set(stored_restrictions) <= set(RESTRICTION_FIELDS):
            msg = "Unresolved restriction names are not grouped by restriction field."
            raise DataIntegrityError(
                msg, context={"key": "unknown_restrictions", "stored_type": type(stored_restrictions).__name__}
            )
        restrictions: list[tuple[RestrictionField, str]] = []
        for field_name, names in cast(dict[RestrictionField, object], stored_restrictions).items():
            restrictions.extend((field_name, name) for name in _strings(names, "unknown_restrictions"))
        return cls().add(
            restrictions=restrictions,
            patterns=_strings(stored_patterns, "unknown_patterns"),
            showcase=_strings(info.get("unknown_showcase_tags", []), "unknown_showcase_tags"),
        )

    def write(self, info: Info) -> None:
        """Store these names in `info`, removing each key that would be empty."""
        restrictions: UnknownRestrictions = {}
        for field_name in RESTRICTION_FIELDS:
            if names := self.restriction_names(field_name):
                restrictions[field_name] = list(names)
        if restrictions:
            info["unknown_restrictions"] = restrictions
        else:
            info.pop("unknown_restrictions", None)
        if self.patterns:
            info["unknown_patterns"] = list(self.patterns)
        else:
            info.pop("unknown_patterns", None)
        if self.showcase:
            info["unknown_showcase_tags"] = list(self.showcase)
        else:
            info.pop("unknown_showcase_tags", None)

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


def _strings(value: object, key: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        msg = "Unresolved tag names must be a list of strings."
        raise DataIntegrityError(msg, context={"key": key, "stored_type": type(value).__name__})
    return cast(list[str], value)


def _unique[T](items: Iterable[T], *, key: Callable[[T], str]) -> list[T]:
    seen: set[str] = set()
    unique: list[T] = []
    for item in items:
        normalized = normalize_tag_name(key(item))
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique.append(item)
    return unique
