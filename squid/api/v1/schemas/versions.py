"""Minecraft-version representations."""

from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from squid.api.validation import request_instant
from squid.core.sentinel import UNSET
from squid.core.versions.domain import Edition, VersionCorrection, VersionEntry


class VersionDetail(BaseModel):
    """One recognized Minecraft release."""

    model_config = ConfigDict(extra="forbid")

    id: int
    edition: Edition
    major: int
    minor: int
    patch: int
    label: str
    release_kind: str
    sort_order: int | None
    display_name: str
    data_version: int | None
    """The world-format number this release writes, or null when none is recorded."""

    released_at: AwareDatetime | None = None
    breaks_compatibility: bool = False

    @classmethod
    def from_domain(cls, entry: VersionEntry) -> Self:
        version = entry.version
        return cls(
            id=entry.id,
            edition=version.edition,
            major=version.major,
            minor=version.minor,
            patch=version.patch,
            label=version.number,
            release_kind=version.release_kind,
            sort_order=version.position,
            display_name=str(version),
            data_version=entry.data_version,
            released_at=entry.released_at.to_stdlib() if entry.released_at is not None else None,
            breaks_compatibility=entry.breaks_compatibility,
        )


class VersionCreateRequest(BaseModel):
    """A release to add, written the way announcements write it, such as `1.21.4`."""

    model_config = ConfigDict(extra="forbid")

    sort_order: int | None = Field(default=None, ge=-2147483648, le=2147483647)
    version: str = Field(min_length=1, max_length=100)
    edition: Edition | None = None
    """Overrides the edition named in `version`, which defaults to Java."""
    released_at: AwareDatetime | None = None
    breaks_compatibility: bool = False


class VersionCorrectionRequest(BaseModel):
    """Omitted fields stay unchanged. A null `data_version` clears it."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=100)
    sort_order: int | None = Field(default=None, ge=-2147483648, le=2147483647)
    edition: Edition | None = None
    major: int | None = Field(default=None, ge=0, le=32767)
    minor: int | None = Field(default=None, ge=0, le=32767)
    patch: int | None = Field(default=None, ge=0, le=32767)
    data_version: int | None = Field(default=None, ge=0, le=2147483647)

    released_at: AwareDatetime | None = None
    breaks_compatibility: bool | None = None

    def to_domain(self) -> VersionCorrection:
        present = self.model_fields_set
        return VersionCorrection(
            edition=self.edition if "edition" in present and self.edition is not None else UNSET,
            label=self.label if self.label is not None else UNSET,
            sort_order=self.sort_order if self.sort_order is not None else UNSET,
            major=self.major if "major" in present and self.major is not None else UNSET,
            minor=self.minor if "minor" in present and self.minor is not None else UNSET,
            patch=self.patch if "patch" in present and self.patch is not None else UNSET,
            data_version=self.data_version if "data_version" in present else UNSET,
            released_at=(
                (request_instant(self.released_at) if self.released_at is not None else None)
                if "released_at" in present
                else UNSET
            ),
            breaks_compatibility=self.breaks_compatibility if self.breaks_compatibility is not None else UNSET,
        )
