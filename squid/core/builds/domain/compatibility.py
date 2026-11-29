"""The evidence behind a build's compatibility with a Minecraft release."""

from dataclasses import dataclass
from datetime import datetime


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
