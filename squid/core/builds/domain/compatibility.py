"""The evidence behind a build's compatibility with a Minecraft release."""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from enum import StrEnum

from squid.core.versions.domain import Edition, ReleaseCatalogue, ReleaseRange


class VersionResultStatus(StrEnum):
    """Whether a report of a build working or failing on a release counts yet.

    Maintainers' and moderators' reports count at once. Other members' reports wait until one
    of them confirms the result.
    """

    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class PendingVersionResults:
    """How many members reported a build working or failing on one release, unconfirmed."""

    build_id: int
    version: str
    works: int
    fails: int


@dataclass(frozen=True, slots=True)
class VersionCompatibility:
    version: str
    origin: str
    basis_version: str | None = None
    reported_at: datetime | None = None
    reported_by: str | None = None
    server_key: str | None = None
    server_only: bool = False


@dataclass(frozen=True, slots=True)
class CompatibilityEvidence:
    """Consecutive releases that share the same evidence, such as one basis or one reporter."""

    releases: ReleaseRange
    origin: str
    basis_version: str | None = None
    reported_at: datetime | None = None
    reported_by: str | None = None
    server_key: str | None = None
    server_only: bool = False

    @classmethod
    def group(
        cls, evidence: Iterable[VersionCompatibility], catalogue: ReleaseCatalogue
    ) -> tuple[CompatibilityEvidence, ...]:
        """Group evidence that reads the same, in release order.

        Reports are filed one release at a time, so reports from the same day group
        together and the group keeps the latest report time. Only assumed releases show
        their basis; every other release is its own basis, which would split each into
        its own group.
        """
        groups: defaultdict[tuple[VersionCompatibility, date | None], list[VersionCompatibility]] = defaultdict(list)
        for item in evidence:
            day = None if item.reported_at is None else item.reported_at.date()
            basis = item.basis_version if item.origin == "assumed" else None
            groups[replace(item, version="", basis_version=basis, reported_at=None), day].append(item)
        grouped = [
            cls(
                releases,
                shared.origin,
                shared.basis_version,
                max((item.reported_at for item in items if item.reported_at is not None), default=None),
                shared.reported_by,
                shared.server_key,
                shared.server_only,
            )
            for (shared, _), items in groups.items()
            for releases in catalogue.ranges(item.version for item in items)
        ]
        return tuple(sorted(grouped, key=lambda each: each.releases.first.sort_key))


class CompatibilityResult(StrEnum):
    """How a build fares in a release: tested working, assumed to work from an earlier release, or tested failing."""

    WORKS = "works"
    ASSUMED = "assumed"
    FAILS = "fails"

    @classmethod
    def of(cls, origin: str) -> CompatibilityResult:
        return {"assumed": cls.ASSUMED, "incompatible": cls.FAILS}.get(origin, cls.WORKS)


@dataclass(frozen=True, slots=True)
class CompatibilityRun:
    """Consecutive releases where a build has the same result, which may rest on several kinds of evidence.

    Assumed releases form their own runs, so a run never mixes what was tested with what was not.
    `only_on` names the server a server-only result holds on; such results form their own runs,
    since they say nothing about the plain game.
    """

    releases: ReleaseRange
    result: CompatibilityResult
    evidence: tuple[CompatibilityEvidence, ...]
    only_on: str | None = None

    @classmethod
    def group(
        cls, evidence: Iterable[VersionCompatibility], catalogue: ReleaseCatalogue
    ) -> tuple[CompatibilityRun, ...]:
        """Group evidence by result into runs of consecutive releases, in release order."""
        results: defaultdict[tuple[CompatibilityResult, str | None], list[VersionCompatibility]] = defaultdict(list)
        for item in evidence:
            results[CompatibilityResult.of(item.origin), item.server_key if item.server_only else None].append(item)
        runs = []
        for (result, only_on), items in results.items():
            parts = CompatibilityEvidence.group(items, catalogue)
            runs.extend(
                cls(releases, result, tuple(part for part in parts if releases.covers(part.releases)), only_on)
                for releases in catalogue.ranges(item.version for item in items)
            )
        return tuple(sorted(runs, key=lambda run: run.releases.first.sort_key))


@dataclass(frozen=True, slots=True)
class CompatibilityChoice:
    """An exact release, optionally selected through a pinned server preset."""

    version: str
    server_key: str | None = None
    server_only: bool = False

    @classmethod
    def parse(cls, value: str) -> CompatibilityChoice:
        kind, _, target = value.partition(":")
        server, _, version = target.partition(":")
        if kind in {"server", "server-only"} and server and version:
            return cls(version, server, kind == "server-only")
        return cls(value)

    @property
    def option_value(self) -> str:
        if self.server_key is None:
            return self.version
        kind = "server-only" if self.server_only else "server"
        return f"{kind}:{self.server_key}:{self.version}"


class BuildEditions(frozenset[str]):
    """Known editions for tag applicability. An empty set permits any tag."""

    @classmethod
    def from_compatibility(cls, spec: str | None, versions: Iterable[str] = ()) -> BuildEditions:
        editions = {value.split(" ", 1)[0] for value in versions}
        if spec:
            claim = CompatibilityChoice.parse(spec.strip()).version
            prefix = claim.split(" ", 1)[0].casefold()
            if prefix in {"java", "bedrock"}:
                editions.add(prefix.title())
            elif re.match(r"^\d+\.\d+", claim):
                editions.add("Java")
        return cls(editions & {"Java", "Bedrock"})

    @classmethod
    def from_answers(cls, answers: Mapping[str, object], reports: Iterable[str] = ()) -> BuildEditions:
        compatibility = answers.get("compatibility")
        if isinstance(compatibility, dict) and isinstance(entries := compatibility.get("editions"), list):
            return cls(
                entry["edition"]
                for entry in entries
                if isinstance(entry, dict)
                and isinstance(entry.get("edition"), str)
                and entry["edition"] in {"Java", "Bedrock"}
            )
        versions = answers.get("versions")
        declared = (v for v in versions if isinstance(v, str)) if isinstance(versions, list) else ()
        spec = answers.get("version_compatibility")
        return cls.from_compatibility(spec if isinstance(spec, str) else None, (*declared, *reports))

    def allows(self, edition: Edition | None) -> bool:
        return edition is None or not self or edition in self
