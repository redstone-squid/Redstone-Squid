"""Attachment and publication read models."""

from dataclasses import dataclass
from enum import StrEnum

from whenever import Instant

from squid.core.errors import DataIntegrityError
from squid.core.i18n import tr
from squid.core.schematics.domain.models import (
    SchematicAnalysis,
    SchematicFormat,
    SchematicLicense,
    SchematicVisibility,
    SimulationResult,
)


class SchematicSharing(StrEnum):
    """Who can download an attachment's original file."""

    PUBLIC = "public"
    WITHDRAWN = "withdrawn"
    """Public once; now only reviewers can. Copies already downloaded keep their license."""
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
        rights_complete = (
            self.license is not None
            and self.rights_attested_at is not None
            and self.rights_attested_by_account_id is not None
        )
        if self.visibility is SchematicVisibility.PUBLIC_DOWNLOAD and not rights_complete:
            msg = tr(
                t"schematics-public-schematic-downloads = "
                t"public schematic downloads require a license and rights attestation"
            )
            raise DataIntegrityError(msg)

    @property
    def is_public_downloadable(self) -> bool:
        """Whether this attachment permits downloading; callers must also check build access."""
        return (
            self.visibility is SchematicVisibility.PUBLIC_DOWNLOAD
            and self.license is not None
            and self.rights_attested_at is not None
            and self.rights_attested_by_account_id is not None
            and self.published_at is not None
            and self.withdrawn_at is None
        )

    @property
    def sharing(self) -> SchematicSharing:
        if self.withdrawn_at is not None:
            return SchematicSharing.WITHDRAWN
        return SchematicSharing.PUBLIC if self.is_public_downloadable else SchematicSharing.REVIEWERS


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
    simulation_evidence: SimulationResult | None = None
    uploaded_by_account_id: int | None = None
    """Account that supplied the file, or None for legacy rows and deleted accounts."""
    attached_at: Instant | None = None
    """When the file was attached to the build, or None before the attachment is stored."""

    def may_license(self, account_id: int | None) -> bool:
        """Whether this account may publish the file under a license: it supplied the file or
        granted its current license."""
        return account_id is not None and account_id in {
            self.uploaded_by_account_id,
            self.publication.rights_attested_by_account_id,
        }


@dataclass(frozen=True, slots=True)
class OutdatedSchematic:
    """A file whose stored analysis came from another engine version or an older reader of ours."""

    sha256: str
    source_format: SchematicFormat
    build_ids: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PublicSchematicDownload:
    """Original bytes plus the typed facts required by a download response."""

    content: bytes
    schematic: StoredSchematic
    license: SchematicLicense
    source_format: SchematicFormat


class AttachmentListSort(StrEnum):
    ID = "id"
