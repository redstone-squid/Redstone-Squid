"""The evidence behind a build's compatibility with a Minecraft release."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from squid.core.versions.domain import Edition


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
        versions = answers.get("versions")
        declared = (v for v in versions if isinstance(v, str)) if isinstance(versions, list) else ()
        spec = answers.get("version_compatibility")
        return cls.from_compatibility(spec if isinstance(spec, str) else None, (*declared, *reports))

    def allows(self, edition: Edition | None) -> bool:
        return edition is None or not self or edition in self
