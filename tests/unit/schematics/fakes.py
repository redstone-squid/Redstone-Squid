"""In-memory schematic ports that do not load the optional native engine."""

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
    SchematicDimensions,
    SchematicFingerprints,
    SchematicFormat,
    SchematicLimits,
    SchematicMetrics,
    SchematicSign,
    VersionLossEntry,
)
from squid.core.schematics.domain.values import Vector3, VerifiedResourcePack
from squid.core.schematics.errors import SchematicSupportUnavailableError
from tests.support.acting import ActorBound


def make_analysis(
    *,
    sha256: str = "0" * 64,
    dimensions: tuple[int, int, int] = (3, 4, 5),
    block_count: int = 42,
    structural: str = "structural-hash",
    shape: str = "shape-hash",
    exact: str = "exact-hash",
    analyzer_version: str = "nucleation-test",
    lattice: AutostackLattice | None = None,
    signs: tuple[SchematicSign, ...] = (),
    block_counts: dict[str, int] | None = None,
) -> SchematicAnalysis:
    """Build a plausible analysis without going anywhere near the engine."""
    width, height, length = dimensions
    return SchematicAnalysis(
        metrics=SchematicMetrics(
            source_format=SchematicFormat.LITEMATIC,
            byte_size=256,
            sha256=sha256,
            dimensions=SchematicDimensions(width, height, length),
            allocated_dimensions=SchematicDimensions(width, height, length),
            block_count=block_count,
            bounding_volume=width * height * length,
            entity_count=0,
            palette_size=3,
            region_names=("Main",),
            signs=signs,
            block_counts=block_counts,
        ),
        fingerprints=SchematicFingerprints(structural=structural, shape=shape, exact=exact),
        analyzer_version=analyzer_version,
        analysis_schema_version=1,
        lattice=lattice,
    )


class FakeSchematicAnalyzer:
    """Return canned results and record calls without parsing schematic bytes or enforcing limits."""

    def __init__(self, analysis: SchematicAnalysis | None = None, *, failure: Exception | None = None) -> None:
        self.analysis = analysis or make_analysis()
        self.failure = failure
        self.analyze_calls: list[tuple[bytes, SchematicFormat | None, bool]] = []
        self.convert_calls: list[tuple[SchematicFormat, int | None]] = []
        self.compare_calls: list[tuple[bytes, bytes, FingerprintPreset, float | None]] = []
        self.render_calls: list[tuple[bytes, RenderRequest, VerifiedResourcePack | None]] = []
        self.door_controls: list[Vector3 | None] = []
        self.render_output = b"\x89PNG\r\n\x1a\nrendered"
        self.comparisons: dict[bytes, SchematicComparison] = {}
        self.capabilities_calls = 0
        self.closed = False

    async def capabilities(self) -> AnalyzerCapabilities:
        self.capabilities_calls += 1
        return AnalyzerCapabilities(
            available=True,
            analyzer_version=self.analysis.analyzer_version,
            can_render=True,
            can_simulate=True,
        )

    async def analyze(
        self,
        data: bytes,
        *,
        limits: SchematicLimits,
        with_lattice: bool = False,
        source_format: SchematicFormat | None = None,
    ) -> SchematicAnalysis:
        self.analyze_calls.append((data, source_format, with_lattice))
        if self.failure is not None:
            raise self.failure
        return self.analysis

    async def convert(
        self, data: bytes, *, target: SchematicFormat, data_version: int | None = None
    ) -> tuple[bytes, tuple[VersionLossEntry, ...]]:
        self.convert_calls.append((target, data_version))
        return b"converted", ()

    async def compare(
        self,
        left: bytes,
        right: bytes,
        *,
        preset: FingerprintPreset,
        timeout_seconds: float | None = None,
    ) -> SchematicComparison:
        self.compare_calls.append((left, right, preset, timeout_seconds))
        return self.comparisons.get(
            right,
            SchematicComparison(preset=preset, identical=left == right, footprint_distance=0.0),
        )

    async def render(
        self, data: bytes, *, request: RenderRequest, resource_pack: VerifiedResourcePack | None = None
    ) -> bytes:
        self.render_calls.append((data, request, resource_pack))
        if self.failure is not None:
            raise self.failure
        return self.render_output

    async def detect_door(
        self, data: bytes, *, source_format: SchematicFormat, control: Vector3 | None = None
    ) -> DoorDetection:
        self.door_controls.append(control)
        return self.analysis.door or DoorDetection()

    async def detect_flight(
        self, data: bytes, *, source_format: SchematicFormat, launches: tuple[Launch, ...] = ()
    ) -> FlightDetection:
        if self.analysis.flight is None:
            raise SchematicSupportUnavailableError
        return self.analysis.flight

    async def autostack(self, data: bytes, *, lattice: AutostackLattice, counts: tuple[int, ...]) -> bytes:
        return b"stacked"

    async def aclose(self) -> None:
        self.closed = True


class FakeSchematicStore(ActorBound):
    """Store attachments and preview metadata in memory.

    Preview reservations always require upload; object readiness and cleanup are not modeled.
    """

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.records: list[tuple[int, str, SchematicAnalysis, bool]] = []
        self.uploaded_by_account_ids: list[int | None] = []
        self.stored: list[StoredSchematic] = []
        self.renders: dict[tuple[int, str], StoredRender] = {}
        self.render_content: dict[str, bytes] = {}
        """Preview bytes keyed by recipe hash, separate from the metadata in renders.

        Tests populate these bytes explicitly because recording a render does not upload its PNG.
        """
        self.door_cycles: dict[int, DoorCycle] = {}

    async def put_file(self, data: bytes, *, source_format: SchematicFormat) -> str:
        import hashlib

        digest = hashlib.sha256(data).hexdigest()
        self.files[digest] = data
        return digest

    async def get_file(self, sha256: str) -> bytes | None:
        return self.files.get(sha256)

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
    ) -> int:
        actor = self.acting_actor()
        self.records.append((build_id, sha256, analysis, primary))
        self.uploaded_by_account_ids.append(actor.linked_account_id)
        if primary:
            self.stored = [
                StoredSchematic(
                    id=stored.id,
                    build_id=stored.build_id,
                    file_sha256=stored.file_sha256,
                    is_primary=False,
                    original_filename=stored.original_filename,
                    analysis=stored.analysis,
                    publication=stored.publication,
                    door_cycle=stored.door_cycle,
                    uploaded_by_account_id=stored.uploaded_by_account_id,
                    attached_at=stored.attached_at,
                )
                if stored.build_id == build_id
                else stored
                for stored in self.stored
            ]
        stored = StoredSchematic(
            id=len(self.records),
            build_id=build_id,
            file_sha256=sha256,
            is_primary=primary,
            original_filename=original_filename,
            analysis=analysis,
            publication=publication or SchematicPublication(),
            uploaded_by_account_id=actor.linked_account_id,
            attached_at=Instant.now(),
        )
        self.stored.append(stored)
        return stored.id

    async def outdated_files(self, analyzer_version: str, *, limit: int) -> tuple[OutdatedSchematic, ...]:
        raise NotImplementedError

    async def record_failed_analysis(self, sha256: str, analyzer_version: str) -> None:
        raise NotImplementedError

    async def replace_analysis(self, analysis: SchematicAnalysis, launches: tuple[Launch, ...]) -> int:
        raise NotImplementedError

    async def public_overview(self, build_id: int) -> tuple[int, StoredSchematic | None]:
        visible = [s for s in await self.list_for_build(build_id) if s.publication.is_public]
        return len(visible), next((s for s in visible if s.is_primary), None)

    async def list_for_build(self, build_id: int) -> list[StoredSchematic]:
        return [stored for stored in self.stored if stored.build_id == build_id]

    async def get_for_build(self, build_id: int, schematic_id: int) -> StoredSchematic | None:
        return next(
            (stored for stored in self.stored if stored.build_id == build_id and stored.id == schematic_id),
            None,
        )

    async def get_featured(self, build_id: int) -> StoredSchematic | None:
        return next((s for s in self.stored if s.build_id == build_id and s.is_primary), None)

    async def find_file_matches(
        self,
        sha256: str,
        *,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        return [
            stored
            for stored in self.stored
            if stored.file_sha256 == sha256 and stored.build_id != scope.exclude_build_id
        ][:limit]

    async def find_fingerprint_matches(
        self,
        fingerprint: str,
        *,
        preset: FingerprintPreset,
        analyzer_version: str,
        scope: DuplicateScope = ALL_BUILDS,
        limit: int = 25,
    ) -> list[StoredSchematic]:
        attribute = {
            FingerprintPreset.STRUCTURAL: "structural",
            FingerprintPreset.SHAPE: "shape",
            FingerprintPreset.EXACT: "exact",
        }[preset]
        return [
            stored
            for stored in self.stored
            if getattr(stored.analysis.fingerprints, attribute) == fingerprint
            and stored.analysis.analyzer_version == analyzer_version
            and stored.build_id != scope.exclude_build_id
        ][:limit]

    async def find_metric_neighbours(
        self,
        metrics: SchematicMetrics,
        *,
        tolerance: float,
        limit: int = 25,
        scope: DuplicateScope = ALL_BUILDS,
    ) -> list[StoredSchematic]:
        low = int(metrics.block_count * (1 - tolerance))
        high = int(metrics.block_count * (1 + tolerance)) + 1
        return [
            stored
            for stored in self.stored
            if low <= stored.analysis.metrics.block_count <= high and stored.build_id != scope.exclude_build_id
        ][:limit]

    async def get_render(self, schematic_id: int, recipe_hash: str) -> StoredRender | None:
        return self.renders.get((schematic_id, recipe_hash))

    async def reserve_preview_object(
        self,
        object_key: str,
        *,
        byte_size: int,
        sha256: str,
    ) -> PreviewObjectReservation:
        return PreviewObjectReservation(object_key, byte_size, sha256, upload_required=True)

    async def mark_preview_object_ready(self, reservation: PreviewObjectReservation) -> None:
        del reservation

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
        stored = next((item for item in self.stored if item.id == schematic_id), None)
        if stored is None or not stored.is_primary:
            return None
        render = StoredRender(schematic_id, recipe_hash, url, width, height, byte_size)
        self.renders[(schematic_id, recipe_hash)] = render
        return render

    async def publish_cached_preview(self, schematic_id: int, recipe_hash: str, url: str) -> bool:
        stored = next((item for item in self.stored if item.id == schematic_id), None)
        render = self.renders.get((schematic_id, recipe_hash))
        return stored is not None and stored.is_primary and render is not None and render.url == url

    async def get_render_content(self, recipe_hash: str, *, max_bytes: int) -> bytes | None:
        content = self.render_content.get(recipe_hash)
        return content if content is not None and len(content) <= max_bytes else None

    async def cleanup_unreferenced_preview_objects(self, *, older_than: Instant, limit: int) -> int:
        del older_than, limit
        return 0

    async def record_door_cycle(self, schematic_id: int, cycle: DoorCycle, *, engine_version: str) -> None:
        del engine_version
        self.door_cycles[schematic_id] = cycle


class FakeVersionResolver:
    """Resolve labels from a supplied mapping, defaulting to one known Java version."""

    def __init__(self, known: dict[str, int] | None = None) -> None:
        self.known = known if known is not None else {"Java 1.16.5": 2586}

    async def data_version_for(self, version_label: str) -> int | None:
        return self.known.get(version_label)

    async def label_for_data_version(self, data_version: int) -> str | None:
        return next((label for label, value in self.known.items() if value == data_version), None)
