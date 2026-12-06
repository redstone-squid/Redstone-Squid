"""Minecraft version domain values."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal, override

from whenever import Instant

from squid.core.pagination import Page, PageSelector, collection_page
from squid.core.sentinel import UNSET
from squid.core.versions.errors import InvalidVersionError

Edition = Literal["Java", "Bedrock"]
VERSION_PATTERN = re.compile(r"^\W*(Java|Bedrock)? ?(\d+)\.(\d+)(?:\.(\d+))?\W*$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class MinecraftVersion:
    """A Minecraft edition and three release-number components."""

    edition: Edition
    major: int
    minor: int
    patch: int

    def __post_init__(self) -> None:
        if min(self.major, self.minor, self.patch) < 0:
            msg = "Release numbers cannot be negative."
            raise InvalidVersionError(msg, context={"version": str(self)})

    @property
    def number(self) -> str:
        """The release number without its edition, e.g. "1.21.5"."""
        return f"{self.major}.{self.minor}.{self.patch}"

    @property
    def sort_key(self) -> tuple[bool, int, int, int]:
        """Release order, with Java before Bedrock."""
        return self.edition == "Bedrock", self.major, self.minor, self.patch

    @override
    def __str__(self) -> str:
        return f"{self.edition} {self.number}"


@dataclass(frozen=True, slots=True)
class ReleaseRange:
    """Consecutive catalogue releases of one edition, from `first` to `last` inclusive.

    `through_newest` means `last` is the edition's newest release, so a compatibility claim
    can be written open-ended, as in "Java 1.21.0+".
    """

    first: MinecraftVersion
    last: MinecraftVersion
    through_newest: bool = False

    def covers(self, other: ReleaseRange) -> bool:
        """Whether every release of `other` is in this range."""
        return self.first.sort_key <= other.first.sort_key and other.last.sort_key <= self.last.sort_key

    @override
    def __str__(self) -> str:
        if self.first == self.last:
            return str(self.first)
        if self.through_newest:
            return f"{self.first}+"
        return f"{self.first} \u2013 {self.last.number}"


class ReleaseCatalogue:
    """Every catalogued release, which decides whether two releases are consecutive."""

    __slots__ = ("_newest", "_releases")

    def __init__(self, releases: Iterable[MinecraftVersion] = ()) -> None:
        ordered = sorted(releases, key=lambda release: release.sort_key)
        self._releases = {str(release): (position, release) for position, release in enumerate(ordered)}
        self._newest = {release.edition: release for release in ordered}

    def ranges(self, names: Iterable[str]) -> tuple[ReleaseRange, ...]:
        """Collapse release names such as "Java 1.21.5" into ranges, Java first.

        Names outside the catalogue are left out, so an empty catalogue yields no ranges.
        """
        known = sorted({self._releases[name] for name in names if name in self._releases})
        runs: list[list[MinecraftVersion]] = []
        previous = -2
        for position, release in known:
            if runs and position == previous + 1 and runs[-1][-1].edition == release.edition:
                runs[-1].append(release)
            else:
                runs.append([release])
            previous = position
        return tuple(ReleaseRange(run[0], run[-1], run[-1] == self._newest[run[-1].edition]) for run in runs)


@dataclass(frozen=True, slots=True)
class VersionEntry:
    """A release in the catalogue, with the world-format number it writes, if known."""

    id: int
    version: MinecraftVersion
    data_version: int | None = None
    released_at: Instant | None = None
    breaks_compatibility: bool = False

    @override
    def __str__(self) -> str:
        return str(self.version)


type Patch[T] = T | UNSET


@dataclass(frozen=True, slots=True)
class VersionCorrection:
    """Fields to change on a catalogue entry. Clearing `data_version` and omitting it differ."""

    edition: Patch[Edition] = UNSET
    major: Patch[int] = UNSET
    minor: Patch[int] = UNSET
    patch: Patch[int] = UNSET
    data_version: Patch[int | None] = UNSET
    released_at: Patch[Instant | None] = UNSET
    breaks_compatibility: Patch[bool] = UNSET

    def apply(self, entry: VersionEntry) -> VersionEntry:
        """Return `entry` with the supplied fields replaced."""
        changes = {
            name: value
            for name in ("edition", "major", "minor", "patch")
            if (value := getattr(self, name)) is not UNSET
        }
        data_version = entry.data_version if self.data_version is UNSET else self.data_version
        return replace(
            entry,
            version=replace(entry.version, **changes),
            data_version=data_version,
            released_at=entry.released_at if self.released_at is UNSET else self.released_at,
            breaks_compatibility=(
                entry.breaks_compatibility if self.breaks_compatibility is UNSET else self.breaks_compatibility
            ),
        )


def parse_version_string(version_string: str) -> tuple[Edition, int, int, int]:
    """Parse an edition and release number, such as `Bedrock 1.21.50`.

    Edition names are case-insensitive. Missing editions default to Java and
    missing patch numbers to zero, so `1.21` becomes ("Java", 1, 21, 0).
    Surrounding punctuation and whitespace are allowed. Invalid syntax raises
    InvalidVersionError; this function does not check the version catalog.
    """
    match = VERSION_PATTERN.match(version_string)
    if not match:
        msg = "Invalid version string format."
        raise InvalidVersionError(msg, context={"version": version_string})

    edition, major, minor, patch = match.groups()
    parsed_edition: Edition = "Bedrock" if edition is not None and edition.lower() == "bedrock" else "Java"
    return parsed_edition, int(major), int(minor), int(patch or 0)


class VersionListSort(StrEnum):
    ID = "id"
    RELEASE = "release"

    def page(self, rows: Sequence[VersionEntry], *, selector: PageSelector, page_size: int) -> Page[VersionEntry]:
        return collection_page(
            rows,
            selector=selector,
            page_size=page_size,
            sort=self,
            identifier=lambda row: row.id,
            display_key=lambda row: tuple(map(int, row.version.sort_key)),
            key_types=(int, int, int, int),
        )
