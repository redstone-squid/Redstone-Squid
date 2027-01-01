"""Minecraft editions and inclusive release ranges declared by a build."""

from collections.abc import Iterable
from typing import Self, override

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic import ValidationError as SchemaError

from squid.core.builds.domain.compatibility import BuildEditions, VersionCompatibility
from squid.core.errors import JSONValue
from squid.core.versions.domain import Edition, MinecraftVersion, ReleaseCatalogue
from squid.core.versions.errors import InvalidVersionError

EDITIONS: tuple[Edition, ...] = ("Java", "Bedrock")


class VersionRange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)
    from_: str = Field(alias="from", min_length=1)
    to: str | None = Field(default=None, exclude_if=lambda value: value is None, min_length=1)

    @classmethod
    def parse(cls, selection: str, edition: Edition, catalogue: ReleaseCatalogue) -> Self:
        """A missing patch number selects all known patches."""
        text = selection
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
        return cls.model_validate({"from": first.number, "to": None if onward else last.number})

    @override
    def __str__(self) -> str:
        if self.to is None:
            return self.from_ + "+"
        return self.from_ if self.to == self.from_ else f"{self.from_} \u2013 {self.to}"


class EditionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    include: tuple[VersionRange, ...] = Field(default=(), exclude_if=lambda ranges: not ranges)
    exclude: tuple[VersionRange, ...] = Field(default=(), exclude_if=lambda ranges: not ranges)

    @classmethod
    def parse(cls, edition: Edition, text: str, catalogue: ReleaseCatalogue) -> Self:
        parts = [part.strip() for part in text.split(",") if part.strip()]
        return cls(
            include=tuple(VersionRange.parse(part, edition, catalogue) for part in parts if not part.startswith("!")),
            exclude=tuple(
                VersionRange.parse(part[1:].strip(), edition, catalogue) for part in parts if part.startswith("!")
            ),
        )

    @override
    def __str__(self) -> str:
        return ", ".join([*map(str, self.include), *(f"!{item}" for item in self.exclude)])

    def normalized(self, edition: Edition, editions: dict[str, MinecraftVersion]) -> Self:
        def merge(ranges: tuple[VersionRange, ...]) -> tuple[VersionRange, ...]:
            for item in ranges:
                start = editions.get(item.from_)
                end = editions.get(item.to or item.from_)
                if start is None or end is None:
                    msg = f"Unknown {edition} release in {item}."
                    raise InvalidVersionError(msg)
                if start.release_kind != end.release_kind or start.sort_key > end.sort_key:
                    msg = "Choose release bounds in order from the same release series."
                    raise InvalidVersionError(msg)
            result: list[VersionRange] = []
            for item in sorted(set(ranges), key=lambda r: (editions[r.from_].sort_key, r.to or "")):
                if (
                    result
                    and (previous_end := result[-1].to) is not None
                    and item.to is not None
                    and editions[item.from_].sort_key <= editions[previous_end].sort_key
                    and editions[result[-1].from_].release_kind == editions[item.from_].release_kind
                ):
                    if editions[item.to].sort_key > editions[previous_end].sort_key:
                        result[-1] = result[-1].model_copy(update={"to": item.to})
                else:
                    # An open range starts an assumption. A later explicit range can restart it after a failure.
                    result.append(item)
            return tuple(result)

        return type(self)(include=merge(self.include), exclude=merge(self.exclude))


class VersionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    java: EditionSpec | None = Field(default=None, exclude_if=lambda value: value is None)
    bedrock: EditionSpec | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def require_edition(self) -> Self:
        if self.java is None and self.bedrock is None:
            msg = "Choose at least one Minecraft edition."
            raise ValueError(msg)
        return self

    @property
    def editions(self) -> dict[Edition, EditionSpec]:
        result: dict[Edition, EditionSpec] = {}
        if self.java is not None:
            result["Java"] = self.java
        if self.bedrock is not None:
            result["Bedrock"] = self.bedrock
        return result

    @property
    def edition_names(self) -> BuildEditions:
        return BuildEditions(self.editions)

    def claims_before(self, java_release: str) -> bool:
        """Whether a claimed range starts before this Java release."""
        bound = MinecraftVersion.parse(java_release, "Java").number_key
        return self.java is not None and any(
            MinecraftVersion.parse(item.from_, "Java").number_key < bound for item in self.java.include
        )

    @override
    def __str__(self) -> str:
        return "\n".join(f"{edition} {spec}".rstrip() for edition, spec in self.editions.items())

    @classmethod
    def from_legacy(cls, value: object) -> Self:
        """Read a declaration from immutable history or a queued finalization payload."""
        if not isinstance(value, dict) or not isinstance(value.get("editions"), list):
            return cls.from_json(value)
        entries: dict[str, EditionSpec] = {}
        for entry in value["editions"]:
            include: list[VersionRange] = []
            exclude: list[VersionRange] = []
            for claim in entry.get("claims", []):
                excluded = claim.get("exclude", False)
                onward = claim["kind"] == "from" or (not excluded and claim.get("onward"))
                end = None if onward else claim.get("last") or claim["first"]
                (exclude if excluded else include).append(
                    VersionRange.model_validate({"from": claim["first"], "to": end})
                )
            entries[entry["edition"].lower()] = EditionSpec(include=tuple(include), exclude=tuple(exclude))
        return cls.from_json(entries)

    @classmethod
    def from_json(cls, value: object) -> Self:
        try:
            return cls.model_validate(value)
        except SchemaError as error:
            msg = "Invalid Minecraft version spec."
            raise InvalidVersionError(msg) from error

    def to_json(self) -> dict[str, JSONValue]:
        return self.model_dump(mode="json", by_alias=True)

    @classmethod
    def read(cls, text: str, edition: Edition, catalogue: ReleaseCatalogue) -> tuple[Self, bool]:
        """Keep recognized ranges even when part of a source post is unclear."""
        understood = True
        claims: dict[Edition, list[tuple[VersionRange, bool]]] = {}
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
                item = VersionRange.parse(part.removeprefix("!").strip(), edition, catalogue)
                selected.append((item, part.startswith("!")))
            except InvalidVersionError:
                understood = False
        claims = claims or {edition: []}
        return cls.from_json(
            {
                name.lower(): EditionSpec(
                    include=tuple(item for item, excluded in parts if not excluded),
                    exclude=tuple(item for item, excluded in parts if excluded),
                )
                for name, parts in claims.items()
            }
        ).normalized(catalogue), understood

    def normalized(self, releases: Iterable[MinecraftVersion]) -> Self:
        catalogue = tuple(releases)
        return type(self).from_json(
            {
                name.lower(): entry.normalized(name, {v.number: v for v in catalogue if v.edition == name})
                for name, entry in self.editions.items()
            }
        )

    def with_default_release(self, catalogue: ReleaseCatalogue, built_in: str | None = None) -> Self:
        entries = self.editions
        for name, entry in entries.items():
            if entry.include or entry.exclude:
                continue
            latest = catalogue.newest(name)
            if built_in and built_in.startswith(f"{name} "):
                number = built_in.split(" ", 1)[1]
                end = None if latest and latest.number == number else number
            elif latest:
                number, end = latest.number, None
            else:
                continue
            entries[name] = EditionSpec(include=(VersionRange.model_validate({"from": number, "to": end}),))
        return type(self).from_json({name.lower(): entry for name, entry in entries.items()})

    def resolve(self, releases: Iterable[MinecraftVersion]) -> tuple[str, ...]:
        return tuple(self.working_releases(ReleaseCatalogue(releases)))

    def working_releases(self, catalogue: ReleaseCatalogue, evidence: Iterable[VersionCompatibility] = ()) -> list[str]:
        """Only positive evidence can restart an open range after a failure."""
        entries = self.normalized(catalogue).editions
        reports = {
            item.version: item
            for item in evidence
            if not item.server_only and item.origin in {"attested", "submission_date", "incompatible"}
        }
        newest = {str(v) for v in catalogue.newest_releases}
        active: set[tuple[Edition, str]] = set()
        open_series: set[tuple[Edition, str]] = set()
        working: list[str] = []
        bounds = {(v.edition, v.number): v for v in catalogue}
        for release in catalogue:
            entry = entries.get(release.edition)
            if entry is None:
                continue
            series = release.edition, release.release_kind
            name = str(release)

            def covers(item: VersionRange, release: MinecraftVersion = release) -> bool:
                first = bounds[release.edition, item.from_]
                return (
                    first.release_kind == release.release_kind
                    and first.sort_key <= release.sort_key
                    and (item.to is None or release.sort_key <= bounds[release.edition, item.to].sort_key)
                )

            starts = any(item.to is None and item.from_ == release.number for item in entry.include)
            if starts:
                open_series.add(series)
            excluded = any(map(covers, entry.exclude))
            report = reports.get(name)
            if release.breaks_compatibility or (report and report.origin == "incompatible"):
                active.discard(series)
            if report:
                if report.origin == "incompatible":
                    continue
                if series in open_series or name in newest:
                    active.add(series)
            elif excluded:
                continue
            elif starts:
                active.add(series)
            elif series not in active and not any(item.to and covers(item) for item in entry.include):
                continue
            working.append(name)
        return working
