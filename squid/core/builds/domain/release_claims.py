"""Declared Minecraft editions and release ranges for a build."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import ClassVar, Literal, override

from pydantic import ConfigDict, StrictBool, TypeAdapter
from pydantic import ValidationError as SchemaError

from squid.core.builds.domain.compatibility import BuildEditions, VersionCompatibility
from squid.core.errors import JSONValue
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseCatalogue
from squid.core.versions.errors import InvalidVersionError

EDITIONS: tuple[Edition, ...] = ("Java", "Bedrock")


@dataclass(frozen=True, slots=True)
class ReleaseClaim:
    """One selection within its edition. Bounds are unprefixed catalogue labels."""

    __pydantic_config__: ClassVar = ConfigDict(extra="forbid")
    kind: Literal["exact", "from", "between"]
    first: str
    last: str | None = None
    exclude: StrictBool = False
    onward: StrictBool = False
    """Whether an exact release or range reached the newest one when it was declared.

    Later releases are then assumed to work too, as they are for "from".
    """

    def __post_init__(self) -> None:
        if self.kind not in {"exact", "from", "between"} or (self.kind == "between") != (self.last is not None):
            msg = "Only a closed release range takes an ending release."
            raise InvalidVersionError(msg)

    @classmethod
    def parse(cls, text: str, edition: Edition, catalogue: ReleaseCatalogue) -> ReleaseClaim:
        """Read one selection such as "1.21.4", "1.21+", "1.16-1.20.4" or "!1.17".

        A release without its patch number stands for all of its patches.

        Raises:
            InvalidVersionError: If the text is not a selection of catalogued releases.
        """
        excluded = text.startswith("!")
        selection = text.removeprefix("!").strip()
        onward = selection.endswith("+")
        # People type ranges with many dashes.
        for dash in "~\uff5e\u2013\u2014":
            selection = selection.replace(dash, "-")
        bounds = [bound.strip().casefold() for bound in selection.removesuffix("+").split("-")]
        releases = [release for release in catalogue if release.edition == edition]

        def matching(bound: str) -> list[MinecraftVersion]:
            exact = [release for release in releases if release.number.casefold() == bound]
            return exact or [
                release for release in releases if not release.label and release.number.rpartition(".")[0] == bound
            ]

        starts, ends = matching(bounds[0]), matching(bounds[-1])
        if len(bounds) > 2 or not starts or not ends:
            msg = f'"{text}" is not a known {edition} version or range.'
            raise InvalidVersionError(msg)
        first, last = starts[0], ends[-1]
        if first.release_kind != last.release_kind or first.sort_key > last.sort_key:
            msg = f'"{text}" needs its releases in order, from the same release series.'
            raise InvalidVersionError(msg)
        if onward:
            return cls("from", first.number, exclude=excluded)
        if first != last:
            return cls("between", first.number, last.number, exclude=excluded)
        return cls("exact", first.number, exclude=excluded)

    @override
    def __str__(self) -> str:
        end = f" \N{EN DASH} {self.last}" if self.kind == "between" else "+" if self.kind == "from" else ""
        if self.onward and not self.exclude:
            end = "+"
        return f"{'!' if self.exclude else ''}{self.first}{end}"

    def select(self, edition: Edition, catalogue: dict[str, MinecraftVersion]) -> tuple[str, ...]:
        first = catalogue.get(f"{edition} {self.first}")
        last = catalogue.get(f"{edition} {self.last}") if self.last is not None else first
        if first is None or last is None:
            msg = f"Unknown {edition} release in compatibility claim."
            raise InvalidVersionError(msg)
        if first.release_kind != last.release_kind or first.sort_key > last.sort_key:
            msg = "Choose release bounds in order from the same release series."
            raise InvalidVersionError(msg)
        if self.kind == "exact":
            return (str(first),)
        return tuple(
            name
            for name, release in catalogue.items()
            if release.edition == edition
            and release.release_kind == first.release_kind
            and first.sort_key <= release.sort_key
            and (self.kind == "from" or release.sort_key <= last.sort_key)
        )


@dataclass(frozen=True, slots=True)
class EditionClaims:
    __pydantic_config__: ClassVar = ConfigDict(extra="forbid")
    edition: Edition
    claims: tuple[ReleaseClaim, ...] = ()

    @classmethod
    def parse(cls, edition: Edition, text: str, catalogue: ReleaseCatalogue) -> EditionClaims:
        """Read comma-separated releases and ranges, such as "1.16-1.20.4, 1.21+"."""
        parts = filter(None, map(str.strip, text.split(",")))
        return cls(edition, tuple(ReleaseClaim.parse(part, edition, catalogue) for part in parts))

    @override
    def __str__(self) -> str:
        return " ".join(filter(None, (self.edition, ", ".join(map(str, self.claims)))))


@dataclass(frozen=True, slots=True)
class BuildCompatibility:
    __pydantic_config__: ClassVar = ConfigDict(extra="forbid")
    editions: tuple[EditionClaims, ...]

    def __post_init__(self) -> None:
        names = {entry.edition for entry in self.editions}
        if not names or names - {"Java", "Bedrock"} or len(names) != len(self.editions):
            msg = "Choose one or both Minecraft editions once each."
            raise InvalidVersionError(msg)

    @classmethod
    def from_json(cls, value: object) -> BuildCompatibility:
        try:
            return _JSON.validate_python(value)
        except SchemaError as error:
            msg = "Invalid Minecraft compatibility declaration."
            raise InvalidVersionError(msg) from error

    @classmethod
    def read(cls, text: str, edition: Edition, catalogue: ReleaseCatalogue) -> tuple[BuildCompatibility, bool]:
        """Read a post's wording, such as "Java 1.8+, !1.16+", as far as the catalogue allows.

        `edition` applies until the text names one. Also return whether every part was understood.
        """
        understood = True
        claims: dict[Edition, list[ReleaseClaim]] = {}
        for part in filter(None, map(str.strip, text.casefold().split(","))):
            named: list[Edition] = [name for name in EDITIONS if name.casefold() in part]
            for name in named:
                edition = name
                part = part.replace(name.casefold(), "")
                claims.setdefault(name, [])
            selected = claims.setdefault(edition, [])
            if not (part := part.strip(" :")):
                continue
            if len(named) > 1:
                understood = False
                continue
            try:
                selected.append(ReleaseClaim.parse(part, edition, catalogue))
            except InvalidVersionError:
                understood = False
        entries = [EditionClaims(name, tuple(claims[name])) for name in EDITIONS if name in claims]
        return cls(tuple(entries or [EditionClaims(edition)])), understood

    def to_json(self) -> dict[str, JSONValue]:
        return _JSON.dump_python(self, mode="json")

    @property
    def edition_names(self) -> BuildEditions:
        return BuildEditions(entry.edition for entry in self.editions)

    def resolve(self, releases: Iterable[MinecraftVersion]) -> tuple[str, ...]:
        """Resolve declarations in catalogue order, applying exclusions within each edition."""
        catalogue = {str(v): v for v in sorted(releases, key=lambda v: v.sort_key)}
        included: set[str] = set()
        excluded: set[str] = set()
        for entry in self.editions:
            for claim in entry.claims:
                (excluded if claim.exclude else included).update(claim.select(entry.edition, catalogue))
        return tuple(name for name in catalogue if name in included and name not in excluded)

    def with_edition(self, changed: EditionClaims) -> BuildCompatibility:
        """Replace the claims of `changed`'s edition."""
        return BuildCompatibility(
            tuple(changed if entry.edition == changed.edition else entry for entry in self.editions)
        )

    def with_default_release(self, catalogue: ReleaseCatalogue, built_in: str | None = None) -> BuildCompatibility:
        """Give each edition without a release `built_in` if it is of that edition, else the newest release."""
        entries: list[EditionClaims] = []
        for entry in self.editions:
            if not entry.claims:
                if built_in is not None and built_in.startswith(f"{entry.edition} "):
                    number = built_in.removeprefix(f"{entry.edition} ")
                else:
                    number = newest.number if (newest := catalogue.newest(entry.edition)) is not None else None
                if number is not None:
                    entry = EditionClaims(entry.edition, (ReleaseClaim("exact", number),))
            entries.append(entry)
        return BuildCompatibility(tuple(entries)).with_onward(map(str, catalogue.newest_releases))

    def with_onward(self, newest: Iterable[str]) -> BuildCompatibility:
        """Mark the claims that reach one of the `newest` releases, as of the declaration.

        Marks already set stay, so saving a build again keeps what its author declared.
        """
        newest = set(newest)
        return BuildCompatibility(
            tuple(
                replace(
                    entry,
                    claims=tuple(
                        replace(claim, onward=True)
                        if claim.kind != "from"
                        and not claim.exclude
                        and f"{entry.edition} {claim.last or claim.first}" in newest
                        else claim
                        for claim in entry.claims
                    ),
                )
                for entry in self.editions
            )
        )

    def working_releases(self, catalogue: ReleaseCatalogue, evidence: Iterable[VersionCompatibility] = ()) -> list[str]:
        """Return the releases an unsaved build would count as working in, given its saved results.

        A claim or result that reached the newest release at its time carries on to later releases,
        until an excluded release or a failure. `refresh_build_compatibility` decides this for saved
        builds, and also stops at releases known to break builds.
        """
        releases = {str(release): release for release in catalogue}
        declared: set[str] = set()
        onward: set[str] = set()
        stops: set[str] = set()
        for entry in self.editions:
            for claim in entry.claims:
                selected = claim.select(entry.edition, releases)
                (stops if claim.exclude else declared).update(selected)
                if not claim.exclude and (claim.onward or claim.kind == "from"):
                    onward.update(selected)
        declared -= stops
        editions = {entry.edition for entry in self.editions}
        newest = {str(release) for release in catalogue.newest_releases}
        for item in evidence:
            if item.server_only or item.version.split(" ", 1)[0] not in editions:
                continue
            if item.origin == "incompatible":
                declared.discard(item.version)
                stops.add(item.version)
            elif item.origin in {"attested", "submission_date"}:
                declared.add(item.version)
                if item.version in newest:
                    onward.add(item.version)
            elif item.origin == "assumed" and item.basis_version is not None:
                # A release counts by assumption only when what it rests on carried on.
                onward.add(item.basis_version)
        carries: dict[tuple[str, str], bool] = {}
        working: list[str] = []
        for name, release in releases.items():
            series = release.edition, release.release_kind
            carries[series] = (carries.get(series, False) and name not in stops) or (
                name in declared and name in onward
            )
            if name in declared or carries[series]:
                working.append(name)
        return working


_JSON = TypeAdapter(BuildCompatibility)
