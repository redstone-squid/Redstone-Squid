"""Declared Minecraft editions and release ranges for a build."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import ClassVar, Literal

from pydantic import ConfigDict, StrictBool, TypeAdapter
from pydantic import ValidationError as SchemaError

from squid.core.builds.domain.compatibility import BuildEditions, CompatibilityChoice
from squid.core.errors import JSONValue
from squid.core.versions.domain import Edition, MinecraftVersion
from squid.core.versions.errors import InvalidVersionError


@dataclass(frozen=True, slots=True)
class ReleaseClaim:
    """One selection within its edition. Bounds are unprefixed catalogue labels."""

    __pydantic_config__: ClassVar = ConfigDict(extra="forbid")
    kind: Literal["exact", "from", "between"]
    first: str
    last: str | None = None
    exclude: StrictBool = False

    def __post_init__(self) -> None:
        if self.kind not in {"exact", "from", "between"} or (self.kind == "between") != (self.last is not None):
            msg = "Only a closed release range takes an ending release."
            raise InvalidVersionError(msg)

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

    def to_json(self) -> dict[str, JSONValue]:
        return _JSON.dump_python(self, mode="json")

    def resolve(self, releases: Iterable[MinecraftVersion]) -> tuple[str, ...]:
        """Resolve declarations in catalogue order, applying exclusions within each edition."""
        catalogue = {str(v): v for v in sorted(releases, key=lambda v: v.sort_key)}
        included: set[str] = set()
        excluded: set[str] = set()
        for entry in self.editions:
            for claim in entry.claims:
                (excluded if claim.exclude else included).update(claim.select(entry.edition, catalogue))
        return tuple(name for name in catalogue if name in included and name not in excluded)

    @classmethod
    def from_legacy(
        cls,
        spec: str | None,
        versions: Iterable[str],
        releases: Iterable[MinecraftVersion],
        *,
        reported_versions: Iterable[str] = (),
        preserve_declared: bool = False,
    ) -> BuildCompatibility:
        """Recover declarations from catalogue rows and interpretable parts of the old text.

        Reports identify an edition without becoming declarations. Keep the original text
        in migration history for labels and freeform notes outside the catalogue.
        With preserve_declared, concrete legacy declarations take precedence over a
        conflicting text range. This preserves the starting points for inferred releases.
        """
        declared = tuple(versions)
        known = BuildEditions.from_compatibility(spec, (*declared, *reported_versions))
        if preserve_declared and spec:
            # Historical catalogue and record filters also recognized edition names
            # inside freeform text, such as "Java and Bedrock".
            text = CompatibilityChoice.parse(spec.strip()).version.casefold()
            known = BuildEditions((*known, *(name for name in ("Java", "Bedrock") if name.lower() in text)))
        groups: dict[Edition, list[ReleaseClaim]] = {}
        for edition in ("Java", "Bedrock"):
            if edition in known:
                groups[edition] = []
        catalogue = {str(v): v for v in sorted(releases, key=lambda v: v.sort_key)}
        if spec:
            choice = CompatibilityChoice.parse(spec.strip())
            if not choice.server_only:
                prefix = re.match(r"^(Java|Bedrock)\b\s*", choice.version, re.I)
                edition = "Bedrock" if prefix and prefix[1].casefold() == "bedrock" else "Java"
                body = choice.version[prefix.end() :] if prefix else choice.version
                for part in body.split(","):
                    claim = _legacy_claim(edition, part.strip(), catalogue)
                    if claim:
                        groups.setdefault(edition, []).append(claim)
        if not groups:
            groups["Java"] = []
        if preserve_declared:
            saved = set(declared)
            for edition, claims in groups.items():
                reconciled: list[ReleaseClaim] = []
                for item in claims:
                    selected = item.select(edition, catalogue)
                    if item.exclude and saved.intersection(selected):
                        # A concrete legacy declaration overrode an exclusion at this release.
                        reconciled.extend(
                            ReleaseClaim("exact", catalogue[name].number, exclude=True)
                            for name in selected
                            if name not in saved
                        )
                    elif item.exclude or saved.issuperset(selected):
                        reconciled.append(item)
                groups[edition] = reconciled
        provisional = cls(tuple(EditionClaims(edition, tuple(claims)) for edition, claims in groups.items()))
        covered = set(provisional.resolve(catalogue.values()))
        for name in dict.fromkeys(declared):
            release = catalogue.get(name)
            if release and name not in covered:
                groups.setdefault(release.edition, []).append(ReleaseClaim("exact", release.number))
        return cls(tuple(EditionClaims(edition, tuple(claims)) for edition, claims in groups.items()))


def _legacy_claim(edition: Edition, part: str, catalogue: dict[str, MinecraftVersion]) -> ReleaseClaim | None:
    excluded = part.startswith("!")
    selection = part.removeprefix("!").strip()
    bounds = re.split(r"\s*[-~\uff5e\u2013\u2014]\s*", selection.removesuffix("+"))
    if not selection or len(bounds) > 2:
        return None

    def matches(bound: str) -> list[MinecraftVersion]:
        if re.fullmatch(r"\d+\.\d+", bound):
            return [v for v in catalogue.values() if v.edition == edition and v.number.startswith(f"{bound}.")]
        return [v for v in catalogue.values() if v.edition == edition and v.number.casefold() == bound.casefold()]

    starts, ends = matches(bounds[0]), matches(bounds[-1])
    if not starts or not ends:
        return None
    first, last = starts[0], ends[-1]
    if first.release_kind != last.release_kind or first.sort_key > last.sort_key:
        return None
    if selection.endswith("+"):
        return ReleaseClaim("from", first.number, exclude=excluded)
    if first != last or len(bounds) > 1:
        return ReleaseClaim("between", first.number, last.number, exclude=excluded)
    return ReleaseClaim("exact", first.number, exclude=excluded)


_JSON = TypeAdapter(BuildCompatibility)
