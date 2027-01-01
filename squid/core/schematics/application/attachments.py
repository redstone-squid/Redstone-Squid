"""Attachment and publication read models."""

from dataclasses import dataclass
from enum import StrEnum

from whenever import Instant

from squid.core.errors import DataIntegrityError
from squid.core.i18n import tr
from squid.core.schematics.domain.doors.detection import DoorCycle
from squid.core.schematics.domain.flight import EngineFlight, FlightStart, Launch, MovementMode
from squid.core.schematics.domain.models import (
    SchematicAnalysis,
    SchematicFormat,
    SchematicLicense,
    SchematicVisibility,
)
from squid.core.schematics.domain.values import Vector3


class SchematicSharing(StrEnum):
    """Who can use an attachment."""

    PUBLIC = "public"
    """Anyone can view and download it."""
    VIEW = "view"
    """Anyone can view it in 3D, but not download it."""
    WITHDRAWN = "withdrawn"
    """Public once; now only for reviewers. Copies already downloaded keep their license."""
    REVIEWERS = "reviewers"


@dataclass(frozen=True, slots=True)
class SchematicPublication:
    """Rights and withdrawal facts governing an attachment."""

    visibility: SchematicVisibility = SchematicVisibility.LEGACY_UNVERIFIED
    license: SchematicLicense | None = None
    rights_attested_at: Instant | None = None
    rights_attested_by_account_id: int | None = None
    published_at: Instant | None = None
    withdrawn_at: Instant | None = None

    def __post_init__(self) -> None:
        attested = self.rights_attested_at is not None and self.rights_attested_by_account_id is not None
        if self.visibility is SchematicVisibility.PUBLIC_DOWNLOAD and not (attested and self.license is not None):
            msg = tr(
                t"schematics-public-schematic-downloads = "
                t"public schematic downloads require a license and rights attestation"
            )
            raise DataIntegrityError(msg)
        if self.visibility is SchematicVisibility.PUBLIC_VIEW and (not attested or self.license is not None):
            msg = "View-only schematics need a rights attestation and carry no license."
            raise DataIntegrityError(msg)

    @property
    def is_public(self) -> bool:
        """Whether anyone may view this attachment in 3D; callers must also check build access."""
        return (
            self.visibility in {SchematicVisibility.PUBLIC_VIEW, SchematicVisibility.PUBLIC_DOWNLOAD}
            and self.published_at is not None
            and self.withdrawn_at is None
        )

    @property
    def is_public_downloadable(self) -> bool:
        """Whether anyone may also download the file."""
        return self.is_public and self.visibility is SchematicVisibility.PUBLIC_DOWNLOAD

    @property
    def sharing(self) -> SchematicSharing:
        if self.withdrawn_at is not None:
            return SchematicSharing.WITHDRAWN
        if not self.is_public:
            return SchematicSharing.REVIEWERS
        return SchematicSharing.PUBLIC if self.is_public_downloadable else SchematicSharing.VIEW


@dataclass(frozen=True, slots=True)
class StoredSchematic:
    """A schematic file that has been analyzed and attached to a build."""

    id: int
    build_id: int
    file_sha256: str
    is_primary: bool
    original_filename: str | None
    analysis: SchematicAnalysis
    publication: SchematicPublication = SchematicPublication()
    door_cycle: DoorCycle | None = None
    """Simulated door timing. It never changes the build's declared timing."""
    flights: tuple[EngineFlight, ...] = ()
    """How each engine saw a flying machine move, ordered by engine name."""
    launches: tuple[Launch, ...] = ()
    """How to start a flying machine, as a person wrote it. Empty if nobody has, even if it flies."""
    uploaded_by_account_id: int | None = None
    """Account that supplied the file, or None for legacy rows and deleted accounts."""
    attached_at: Instant | None = None
    """When the file was attached to the build, or None before the attachment is stored."""

    def starts(self, modes: tuple[MovementMode, ...]) -> tuple[FlightStart, ...]:
        """How to start a machine that flies in `modes`.

        These are the launches a person wrote. If nobody has written any, they are the ones an engine found,
        one for each of `modes` that an engine saw.
        """
        seen = [
            (launch, mode.displacement)
            for mode in modes
            for flight in self.flights
            for run, launch in zip(flight.modes, flight.launches, strict=False)
            if (run.displacement, run.cycle_time) == (mode.displacement, mode.cycle_time)
        ]
        if self.launches:
            goes = dict(seen)
            return tuple(FlightStart(launch, goes.get(launch)) for launch in self.launches)
        found: dict[Vector3, Launch] = {}
        for launch, displacement in seen:
            found.setdefault(displacement, launch)
        return tuple(FlightStart(launch, displacement) for displacement, launch in found.items())

    def may_license(self, account_id: int | None) -> bool:
        """Whether this account may publish the file under a license: it supplied the file or
        granted its current license."""
        return account_id is not None and account_id in {
            self.uploaded_by_account_id,
            self.publication.rights_attested_by_account_id,
        }


@dataclass(frozen=True, slots=True)
class OutdatedSchematic:
    """A file whose stored analysis came from another engine version or an older reader of ours.

    Attachments of one file whose launches differ are listed apart, because launches decide how it flies.
    """

    sha256: str
    source_format: SchematicFormat
    build_ids: tuple[int, ...]
    launches: tuple[Launch, ...] = ()


@dataclass(frozen=True, slots=True)
class PublicSchematicDownload:
    """Original bytes plus the typed facts required by a download response."""

    content: bytes
    schematic: StoredSchematic
    license: SchematicLicense
    source_format: SchematicFormat


class AttachmentListSort(StrEnum):
    ID = "id"
