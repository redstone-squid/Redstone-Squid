"""Minecraft version domain values."""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Literal, override

from whenever import Instant

from squid.core.pagination import Page, PageSelector, collection_page
from squid.core.sentinel import UNSET
from squid.core.versions.errors import InvalidVersionError

Edition = Literal["Java", "Bedrock"]
VERSION_PATTERN = re.compile(r"^\W*(Java|Bedrock)? ?(\d+)\.(\d+)(?:\.(\d+))?\W*$", re.IGNORECASE)
_MAX_RELEASE_NUMBER = 32767


@dataclass(frozen=True, slots=True)
class MinecraftVersion:
    """A numbered release, with its historical Beta label and stored catalogue position when applicable."""

    edition: Edition
    major: int
    minor: int
    patch: int

    label: str | None = None
    position: int | None = field(default=None, compare=False)
    breaks_compatibility: bool = field(default=False, compare=False)

    @classmethod
    def parse(cls, value: str, edition: Edition | None = None) -> MinecraftVersion:
        beta = re.fullmatch(
            r"(?:(Java|Bedrock)\s+)?Beta\s+(\d+)[.](\d+)(?:[.](\d+))?(_\d+)?", value.strip(), re.I | re.ASCII
        )
        if beta:
            prefix, major, minor, patch, suffix = beta.groups()
            if (edition or (prefix or "Java").title()) != "Java":
                msg = "Historical Beta releases belong to Java."
                raise InvalidVersionError(msg)
            label = f"Beta {major}.{minor}" + (f".{patch}" if patch else "") + (suffix or "")
            try:
                numbers = int(major), int(minor), int(patch or 0)
                if suffix:
                    int(suffix[1:])  # Also needed when ordering by revision.
            except ValueError as error:
                raise InvalidVersionError(context={"version": value}) from error
            return cls("Java", *numbers, label)
        parsed, major, minor, patch = parse_version_string(value)
        return cls(edition or parsed, major, minor, patch)

    @property
    def release_kind(self) -> str:
        return "beta" if self.label else "release"

    @property
    def number_key(self) -> tuple[bool, int, int, int, int]:
        revision = self.label.partition("_")[2] if self.label else ""
        return self.label is None, self.major, self.minor, self.patch, int(revision or 0)

    def __post_init__(self) -> None:
        if self.label and self.edition != "Java":
            msg = "Historical Beta releases belong to Java."
            raise InvalidVersionError(msg)
        if max(self.major, self.minor, self.patch) > _MAX_RELEASE_NUMBER or min(self.major, self.minor, self.patch) < 0:
            msg = "Release numbers must be between 0 and 32767."
            raise InvalidVersionError(msg, context={"version": str(self)})

    @property
    def number(self) -> str:
        """The release number without its edition, e.g. "1.21.5"."""
        return self.label or f"{self.major}.{self.minor}.{self.patch}"

    @property
    def sort_key(self) -> tuple[bool, int, bool, int, int, int, int]:
        """Release order, with Java before Bedrock."""
        return (self.edition == "Bedrock", self.position or 0, *self.number_key)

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
        if self.through_newest:
            return f"{self.first}+"
        if self.first == self.last:
            return str(self.first)
        return f"{self.first} \u2013 {self.last.number}"


class ReleaseCatalogue:
    """Every catalogued release, which decides whether two releases are consecutive."""

    __slots__ = ("_newest", "_releases")

    def __init__(self, releases: Iterable[MinecraftVersion] = ()) -> None:
        ordered = sorted(releases, key=lambda release: release.sort_key)
        self._releases = {str(release): (position, release) for position, release in enumerate(ordered)}
        self._newest = {(release.edition, release.release_kind): release for release in ordered}

    def __iter__(self) -> Iterator[MinecraftVersion]:
        """Yield every release in order, Java first."""
        return (release for _, release in self._releases.values())

    @property
    def newest_releases(self) -> tuple[MinecraftVersion, ...]:
        """The last release of each edition and series."""
        return tuple(self._newest.values())

    def newest(self, edition: Edition) -> MinecraftVersion | None:
        """Return the edition's newest full release, or None when it has none."""
        return self._newest.get((edition, "release"))

    def ranges(self, names: Iterable[str]) -> tuple[ReleaseRange, ...]:
        """Collapse release names such as "Java 1.21.5" into ranges, Java first.

        Names outside the catalogue are left out, so an empty catalogue yields no ranges.
        """
        known = sorted({self._releases[name] for name in names if name in self._releases})
        runs: list[list[MinecraftVersion]] = []
        previous = -2
        for position, release in known:
            if (
                runs
                and position == previous + 1
                and (runs[-1][-1].edition, runs[-1][-1].release_kind) == (release.edition, release.release_kind)
            ):
                runs[-1].append(release)
            else:
                runs.append([release])
            previous = position
        return tuple(
            ReleaseRange(run[0], run[-1], run[-1] == self._newest[run[-1].edition, run[-1].release_kind])
            for run in runs
        )


@dataclass(frozen=True, slots=True)
class VersionEntry:
    """A release in the catalogue, with the world-format number it writes, if known."""

    id: int
    version: MinecraftVersion
    data_version: int | None = None
    released_at: Instant | None = None
    breaks_compatibility: bool = False

    def newest_first_key(self) -> tuple[bool, tuple[int, ...]]:
        """List Java first, newest to oldest within each edition."""
        edition, *chronology = self.version.sort_key
        return edition, tuple(-value for value in chronology)

    @override
    def __str__(self) -> str:
        return str(self.version)


type Patch[T] = T | UNSET


@dataclass(frozen=True, slots=True)
class VersionCorrection:
    """Fields to change on a catalogue entry. Clearing `data_version` and omitting it differ."""

    label: Patch[str] = UNSET
    sort_order: Patch[int] = UNSET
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
        version = entry.version
        if self.label is not UNSET:
            version = MinecraftVersion.parse(self.label, changes.pop("edition", version.edition))
        if version.label and changes.keys() & {"major", "minor", "patch"}:
            msg = "Correct a Beta version using its label."
            raise InvalidVersionError(msg)
        if changes:
            version = replace(version, position=None, **changes)
        if self.sort_order is not UNSET:
            version = replace(version, position=self.sort_order)
        data_version = entry.data_version if self.data_version is UNSET else self.data_version
        return replace(
            entry,
            version=version,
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
    try:
        numbers = int(major), int(minor), int(patch or 0)
    except ValueError as error:
        raise InvalidVersionError(context={"version": version_string}) from error
    if max(numbers) > _MAX_RELEASE_NUMBER:
        raise InvalidVersionError(context={"version": version_string})
    return parsed_edition, *numbers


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
            key_types=(int,) * 7,
        )
