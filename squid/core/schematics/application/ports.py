"""Application ports for schematic analysis and storage."""

from typing import Protocol

from whenever import Instant

from squid.core.schematics.application.attachments import OutdatedSchematic, SchematicPublication, StoredSchematic
from squid.core.schematics.application.commands import RenderRequest
from squid.core.schematics.application.duplicates import ALL_BUILDS, DuplicateScope
from squid.core.schematics.application.previews import PreviewObjectReservation, StoredRender
from squid.core.schematics.domain.doors.detection import DoorCycle, DoorDetection
from squid.core.schematics.domain.flight import FlightDetection, Launch
from squid.core.schematics.domain.models import (
    AnalyzerCapabilities,
    AutostackLattice,
    FingerprintPreset,
    SchematicAnalysis,
    SchematicComparison,
    SchematicFormat,
    SchematicLimits,
    SchematicMetrics,
    VersionLossEntry,
)
from squid.core.schematics.domain.values import Vector3, VerifiedResourcePack


class SchematicAnalyzer(Protocol):
    """Native schematic operations, executed off the event loop.

    Implementations take bytes and return domain values. They deliberately do not accept or
    return engine handles: a schematic object reused across calls would carry a cached
    simulation world with it, so every operation reloads from bytes.
    """

    async def analyze(
        self,
        data: bytes,
        *,
        limits: SchematicLimits,
        with_lattice: bool = False,
        source_format: SchematicFormat | None = None,
    ) -> SchematicAnalysis:
        """Read metrics, fingerprints, and optionally a repeating lattice from the supplied bytes.

        source_format carries the caller's format hint, including filename-based detection. When
        omitted, adapters infer the format from bytes alone. The hint does not replace parsing.
        """
        ...

    async def convert(
        self, data: bytes, *, target: SchematicFormat, data_version: int | None = None
    ) -> tuple[bytes, tuple[VersionLossEntry, ...]]: ...

    async def compare(
        self,
        left: bytes,
        right: bytes,
        *,
        preset: FingerprintPreset,
        timeout_seconds: float | None = None,
    ) -> SchematicComparison:
        """Compare two files; timeout_seconds requests an adapter-specific operation deadline."""
        ...

    async def render(
        self, data: bytes, *, request: RenderRequest, resource_pack: VerifiedResourcePack | None = None
    ) -> bytes: ...

    async def detect_door(
        self, data: bytes, *, source_format: SchematicFormat, control: Vector3 | None = None
    ) -> DoorDetection:
        """Open and close a door with one lever or button, and describe its hallway and timing.

        Without `control`, an annotated or sole control is used. Raise AmbiguousSimulationInputError
        if `control` is not a lever or button.
        """
        ...

    async def detect_flight(
        self, data: bytes, *, source_format: SchematicFormat, launches: tuple[Launch, ...] = ()
    ) -> FlightDetection:
        """Find how a flying machine moves, in every engine that supports it.

        With `launches`, only those are tried. Otherwise every piston and observer is.
        Raise SchematicSupportUnavailableError if the worker has no flight simulator.
        """
        ...

    async def autostack(self, data: bytes, *, lattice: AutostackLattice, counts: tuple[int, ...]) -> bytes: ...

    async def capabilities(self) -> AnalyzerCapabilities: ...

    async def aclose(self) -> None:
        """Release any process-level resources this analyzer owns."""
        ...


class SchematicRepository(Protocol):
    """Persistence operations required by the schematic service."""

    async def put_file(self, data: bytes, *, source_format: SchematicFormat) -> str:
        """Store bytes content-addressed by SHA-256 and return the digest."""
        ...

    async def get_file(self, sha256: str) -> bytes | None:
        """Return verified bytes, or None if no metadata exists for the digest.

        Raise DataIntegrityError if registered bytes are missing or fail integrity checks.
        """
        ...

    async def record_analysis(
        self,
        build_id: int,
        sha256: str,
        analysis: SchematicAnalysis,
        *,
        primary: bool,
        original_filename: str | None = None,
        publication: SchematicPublication | None = None,
        launches: tuple[Launch, ...] | None = None,
    ) -> int: ...

    async def outdated_files(self, analyzer_version: str, *, limit: int) -> tuple[OutdatedSchematic, ...]:
        """List attached files that an older analyzer read or whose launches changed since, changed launches first.

        Leave out files this version already failed to read.
        """
        ...

    async def record_failed_analysis(self, sha256: str, analyzer_version: str) -> None:
        """Leave the file out of `outdated_files` until the analyzer or the file's launches change."""
        ...

    async def replace_analysis(self, analysis: SchematicAnalysis, launches: tuple[Launch, ...]) -> int:
        """Store an analysis made with `launches` on the outdated attachments that have the same ones.

        Return how many there were.

        Uploader, publication, and attachment time stay as they are.
        """
        ...

    async def public_overview(self, build_id: int) -> tuple[int, StoredSchematic | None]: ...

    async def list_for_build(self, build_id: int) -> list[StoredSchematic]: ...

    async def get_for_build(self, build_id: int, schematic_id: int) -> StoredSchematic | None: ...

    async def get_featured(self, build_id: int) -> StoredSchematic | None:
        """Return the attachment marked is_primary, or None if the build has no primary.

        This is the featured attachment used for generated previews, conversion, and timing.
        Secondary attachments are not used as a fallback.
        """
        ...

    async def find_file_matches(
        self,
        sha256: str,
        *,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        """Return builds attached to exactly the same uploaded bytes."""
        ...

    async def find_fingerprint_matches(
        self,
        fingerprint: str,
        *,
        preset: FingerprintPreset,
        analyzer_version: str,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        """Return schematics sharing a fingerprint, restricted to one analyzer version.

        Fingerprints are only comparable within the version that produced them, so callers
        must never widen this beyond a single `analyzer_version`.
        """
        ...

    async def find_metric_neighbours(
        self,
        metrics: SchematicMetrics,
        *,
        tolerance: float,
        limit: int = 25,
        scope: DuplicateScope = ALL_BUILDS,
    ) -> list[StoredSchematic]:
        """Shortlist schematics of comparable size for pairwise near-duplicate ranking."""
        ...

    async def record_door_cycle(self, schematic_id: int, cycle: DoorCycle, *, engine_version: str) -> None:
        """Replace one attachment's simulated door timing."""
        ...


class SchematicPreviewPublisher(Protocol):
    """Persistence operations for generated preview recipes and publication."""

    async def get_render(self, schematic_id: int, recipe_hash: str) -> StoredRender | None: ...

    async def reserve_preview_object(
        self,
        object_key: str,
        *,
        byte_size: int,
        sha256: str,
    ) -> PreviewObjectReservation: ...

    async def mark_preview_object_ready(self, reservation: PreviewObjectReservation) -> None:
        """Record readiness after the caller verifies the reserved upload."""
        ...

    async def publish_fresh_preview(
        self,
        schematic_id: int,
        recipe_hash: str,
        url: str,
        object_key: str,
        *,
        width: int,
        height: int,
        byte_size: int,
    ) -> StoredRender | None:
        """Record and publish a generated preview only while its source remains featured."""
        ...

    async def publish_cached_preview(self, schematic_id: int, recipe_hash: str, url: str) -> bool:
        """Publish a cached generated preview only while its source remains featured."""
        ...

    async def get_render_content(self, recipe_hash: str, *, max_bytes: int) -> bytes | None: ...

    async def cleanup_unreferenced_preview_objects(self, *, older_than: Instant, limit: int) -> int: ...


class SchematicResourcePackProvider(Protocol):
    """Lazy source for digest-verified resource-pack bytes and media metadata."""

    async def load(self) -> VerifiedResourcePack: ...

    async def aclose(self) -> None: ...


class SchematicVersionResolver(Protocol):
    """Translation between Minecraft version labels and numeric data versions."""

    async def data_version_for(self, version_label: str) -> int | None: ...

    async def label_for_data_version(self, data_version: int) -> str | None: ...
