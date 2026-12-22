"""Declared Minecraft editions and release ranges for a build."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import ClassVar, Literal, override

from pydantic import ConfigDict, StrictBool, TypeAdapter
from pydantic import ValidationError as SchemaError

from squid.core.builds.domain.compatibility import BuildEditions, CompatibilityChoice
from squid.core.errors import JSONValue
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseCatalogue, ReleaseRange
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

    @override
    def __str__(self) -> str:
        end = f" \N{EN DASH} {self.last}" if self.kind == "between" else "+" if self.kind == "from" else ""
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
    def of_span(cls, edition: Edition, works: str | None, breaks: str | None) -> EditionClaims:
        """Return the claims of a build that works from one release until another."""
        if works is None and breaks is not None:
            msg = "Say which version it works from as well."
            raise InvalidVersionError(msg)
        return cls(
            edition,
            (
                *(() if works is None else (ReleaseClaim("exact", works),)),
                *(() if breaks is None else (ReleaseClaim("exact", breaks, exclude=True),)),
            ),
        )

    @classmethod
    def parse(cls, edition: Edition, text: str, catalogue: ReleaseCatalogue) -> EditionClaims:
        """Read comma-separated releases and ranges, such as "1.16-1.20.4, 1.21+"."""
        releases = {str(release): release for release in catalogue}
        claims: list[ReleaseClaim] = []
        for part in filter(None, map(str.strip, text.split(","))):
            claim = _legacy_claim(edition, part, releases)
            if claim is None:
                msg = f'"{part}" is not a known {edition} version or range.'
                raise InvalidVersionError(msg)
            claims.append(claim)
        return cls(edition, tuple(claims))

    @property
    def span(self) -> tuple[str | None, str | None] | None:
        """The release the build works from and the one it stops working in, each None when unstated.

        None when the claims say something else, such as a range with an end or two separate ranges.
        """
        works = [claim.first for claim in self.claims if not claim.exclude]
        breaks = [claim.first for claim in self.claims if claim.exclude]
        closed = any(claim.kind == "between" and not claim.exclude for claim in self.claims)
        if closed or len(works) > 1 or len(breaks) > len(works):
            return None
        return next(iter(works), None), next(iter(breaks), None)

    @override
    def __str__(self) -> str:
        if self.span is None:
            return f"{self.edition} {', '.join(map(str, self.claims))}"
        works, breaks = self.span
        if works is None:
            return self.edition
        return f"{self.edition} {works}+" + (f", <{breaks}" if breaks is not None else "")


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
        return BuildCompatibility(tuple(entries))

    def working_releases(
        self, catalogue: ReleaseCatalogue, *, works: Iterable[str] = (), fails: Iterable[str] = ()
    ) -> list[str]:
        """Return the releases an unsaved build would count as working in.

        A build keeps working in later releases until an excluded release or one in `fails`.
        `refresh_build_compatibility` decides this for saved builds, and also stops at releases
        known to break builds.
        """
        editions = {entry.edition for entry in self.editions}
        releases = list(catalogue)
        declared = set(self.resolve(releases)) - set(fails)
        starts = declared | {name for name in works if name.split(" ", 1)[0] in editions}
        excluded = {
            name
            for entry in self.editions
            for claim in entry.claims
            if claim.exclude
            for name in claim.select(entry.edition, {str(release): release for release in releases})
        }
        stops = (excluded | set(fails)) - starts
        working: dict[tuple[str, str], bool] = {}
        names: list[str] = []
        for release in releases:
            series, name = (release.edition, release.release_kind), str(release)
            working[series] = name in starts or (working.get(series, False) and name not in stops)
            if working[series]:
                names.append(name)
        return names

    def stated_ranges(
        self, catalogue: ReleaseCatalogue, working: Iterable[str], *, works: Iterable[str] = ()
    ) -> tuple[ReleaseRange, ...]:
        """Return the `working` releases as their author wrote them, so "1.16 - 1.20.4" keeps its end.

        Releases after a closed range count as working, but only by assumption, so they are left out
        until another claim or a result in `works` covers them. A single release is open-ended when
        nothing later is claimed, and otherwise stands for itself.
        """
        working, reported = set(working), set(works)
        declared = self.resolve(catalogue)
        open_ended = {
            f"{entry.edition} {claim.first}"
            for entry in self.editions
            for claim in entry.claims
            if claim.kind == "exact" and not claim.exclude
        }
        releases = {str(release): release for release in catalogue}
        onward = {
            name
            for entry in self.editions
            for claim in entry.claims
            if claim.kind == "from" and not claim.exclude
            for name in claim.select(entry.edition, releases)
        }
        last = {
            (release.edition, release.release_kind): str(release) for release in catalogue if str(release) in declared
        }
        closed: dict[tuple[str, str], bool] = {}
        stated: list[str] = []
        for release in catalogue:
            series, name = (release.edition, release.release_kind), str(release)
            if name in declared:
                closed[series] = name not in onward and not (name == last[series] and name in open_ended)
            elif name in reported:
                closed[series] = False
            elif closed.get(series, False):
                continue
            if name in working:
                stated.append(name)
        return tuple(
            replace(span, through_newest=False)
            if closed.get((span.last.edition, span.last.release_kind), False)
            else span
            for span in catalogue.ranges(stated)
        )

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
