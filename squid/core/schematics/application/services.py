"""Schematic application services."""

import contextlib
import logging
from collections.abc import Generator, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import anyio

from squid.core.actors import Actor, WorkerActor
from squid.core.errors import DataIntegrityError, InfrastructureError, SquidError
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, collection_page
from squid.core.permissions.domain.catalogue import (
    BUILD_SCHEMATIC_DOWNLOAD_PRIVATE,
    BUILD_SCHEMATIC_MEASURE_TIMING,
    BUILD_SCHEMATIC_VIEW_PRIVATE,
)
from squid.core.schematics.application.attachments import (
    AttachmentListSort,
    OutdatedSchematic,
    PublicSchematicDownload,
    SchematicPublication,
    StoredSchematic,
)
from squid.core.schematics.application.commands import ConvertRequest, IngestRequest, RenderRequest
from squid.core.schematics.application.duplicates import (
    ALL_BUILDS,
    DuplicateCandidate,
    DuplicateDetectionPolicy,
    DuplicateScope,
    DuplicateTier,
)
from squid.core.schematics.application.ports import (
    SchematicAnalyzer,
    SchematicRepository,
    SchematicVersionResolver,
)
from squid.core.schematics.application.preview_service import SchematicPreviewService
from squid.core.schematics.application.previews import (
    CachedRender,
    FreshRender,
    PreviewObjectReservation,
    RenderedSchematic,
    RenderPreparation,
    RenderSkipReason,
    StoredRender,
)
from squid.core.schematics.application.video_service import SchematicVideoService
from squid.core.schematics.domain.doors.detection import MAX_WORLD_VOLUME, DoorCycle, DoorDetection
from squid.core.schematics.domain.flight import Launch
from squid.core.schematics.domain.formats import inflated_size_at_most, sniff_schematic_format
from squid.core.schematics.domain.models import (
    ANALYSIS_SCHEMA_VERSION,
    AnalyzerCapabilities,
    FingerprintPreset,
    SchematicAnalysis,
    SchematicComparison,
    SchematicFormat,
    SchematicLimits,
    Vector3,
    VersionLossEntry,
)
from squid.core.schematics.errors import (
    InvalidSchematicError,
    SchematicNotFoundError,
    SchematicSupportUnavailableError,
    SchematicTooLargeError,
    SchematicWorkerCrashedError,
)
from squid_i18n import Text, md

if TYPE_CHECKING:
    from squid.core.permissions.application import PermissionService

logger = logging.getLogger(__name__)

_DEFAULT_DUPLICATE_POLICY = DuplicateDetectionPolicy()


@dataclass(frozen=True, slots=True)
class IngestedSchematic:
    """The result of accepting one upload: its digest and what the engine read from it."""

    sha256: str
    analysis: SchematicAnalysis


class SchematicService:
    """Analyze schematic files and make their results available to build workflows.

    Ingestion stores the uploaded bytes and measures the structure they contain.
    Recording that analysis creates a build attachment: several builds can share
    the same file while keeping their own primary selection and publication rights.
    A build's featured attachment supplies conversions and timing measurements;
    SchematicPreviewService uses it for generated previews.

    Ingestion checks compressed and decompressed size before invoking the native
    analyzer. Format sniffing chooses a likely parser; the analyzer validates the
    NBT structure. The application receives plain analysis values, never native
    engine objects.
    """

    def __init__(
        self,
        analyzer: SchematicAnalyzer,
        store: SchematicRepository,
        versions: SchematicVersionResolver,
        *,
        actor: Actor,
        permissions: PermissionService,
        previews: SchematicPreviewService,
        poisoned: set[str],
        limits: SchematicLimits | None = None,
        engine_installed: bool = True,
        duplicates: DuplicateDetectionPolicy = _DEFAULT_DUPLICATE_POLICY,
        videos: SchematicVideoService | None = None,
    ) -> None:
        self._actor = actor
        self.videos = videos
        self._analyzer = analyzer
        self._store = store
        self._versions = versions
        self._limits = limits or SchematicLimits()
        self._permissions = permissions
        self._available = engine_installed
        self._duplicates = duplicates
        self._poisoned = poisoned
        self._preview_service = previews

    @property
    def available(self) -> bool:
        """Whether schematic features should be offered at all on this instance."""
        return self._available

    @property
    def limits(self) -> SchematicLimits:
        """The budgets callers must apply before reading an attachment."""
        return self._limits

    @property
    def previews(self) -> SchematicPreviewService:
        """The application-owned preview orchestration boundary."""
        return self._preview_service

    async def capabilities(self) -> AnalyzerCapabilities:
        if not self._available:
            return AnalyzerCapabilities(available=False, unavailable_reason="The schematic engine is not installed.")
        return await self._analyzer.capabilities()

    async def ingest(self, request: IngestRequest) -> IngestedSchematic:
        """Check, store, and analyze one uploaded file.

        Store the bytes before analysis so a file that crashes the engine remains available to
        reproduce the failure. Identical uploads share stored bytes but are analyzed again. Digests
        that crashed a worker during this service's lifetime are refused before analysis.
        """
        self._require_available()
        source_format = self._vet(request.data, filename=request.filename)
        sha256 = await self._store.put_file(request.data, source_format=source_format)

        self._refuse_poisoned(sha256)
        analysis = await self._analyze(
            sha256, request.data, source_format=source_format, with_lattice=request.with_lattice
        )
        return IngestedSchematic(sha256, await self._with_simulation(request.data, analysis, request.launches))

    async def _analyze(
        self, sha256: str, data: bytes, *, source_format: SchematicFormat, with_lattice: bool = True
    ) -> SchematicAnalysis:
        with self._quarantining(sha256, operation="analyze"):
            return await self._analyzer.analyze(
                data, limits=self._limits, with_lattice=with_lattice, source_format=source_format
            )

    async def _with_simulation(
        self, data: bytes, analysis: SchematicAnalysis, launches: tuple[Launch, ...]
    ) -> SchematicAnalysis:
        """Add what running the schematic shows, if it has pistons: a door, or else a flying machine.

        Someone who wrote launches already knows that it flies, so those skip the door.
        """
        metrics = analysis.metrics
        names = {state.partition("[")[0] for state in metrics.block_counts or ()}
        if (
            not names & {"minecraft:piston", "minecraft:sticky_piston"}
            or metrics.allocated_dimensions.volume > MAX_WORLD_VOLUME
        ):
            return analysis
        # Optional simulation must not reject an otherwise readable upload.
        if not launches:
            try:
                with self._quarantining(metrics.sha256, operation="detect_door"):
                    door = await self._analyzer.detect_door(data, source_format=metrics.source_format)
            except SquidError as exc:
                logger.warning("Door detection for %s failed: %s", metrics.sha256, exc)
                door = DoorDetection(reason="Door simulation was unavailable.")
            analysis = replace(analysis, door=door)
            if door.candidates:
                return analysis
        try:
            with self._quarantining(metrics.sha256, operation="detect_flight"):
                flight = await self._analyzer.detect_flight(
                    data, source_format=metrics.source_format, launches=launches
                )
        except SchematicSupportUnavailableError:
            return analysis
        except SquidError as exc:
            logger.warning("Flight detection for %s failed: %s", metrics.sha256, exc)
            return analysis
        return replace(analysis, flight=flight)

    async def outdated_files(self) -> tuple[OutdatedSchematic, ...]:
        """List attached files whose stored analysis this release would no longer produce."""
        self._actor.require_worker()
        capabilities = await self.capabilities()
        if capabilities.analyzer_version is None:
            raise SchematicSupportUnavailableError(developer_action=capabilities.unavailable_reason)
        return await self._store.outdated_files(capabilities.analyzer_version)

    async def reanalyze(self, file: OutdatedSchematic) -> int:
        """Analyze a stored file again under the upload limits, returning how many attachments it updated.

        Returns 0 if every build dropped or refreshed the file meanwhile. A failure leaves the old analysis.
        """
        self._actor.require_worker()
        data = await self._store.get_file(file.sha256)
        if data is None:
            return 0
        # The stored format stands in for the uploaded name, which only matters when the bytes are inconclusive.
        source_format = self._vet(data, filename=f"schematic.{file.source_format}")
        analysis = await self._analyze(file.sha256, data, source_format=source_format)
        if analysis.analysis_schema_version != ANALYSIS_SCHEMA_VERSION:
            msg = "The schematic worker runs another release. Deploy it before analyzing files again."
            raise InfrastructureError(msg, resource="schematic")
        analysis = await self._with_simulation(data, analysis, file.launches)
        return await self._store.replace_analysis(analysis, file.launches)

    async def reanalyze_relaunched(self) -> None:
        """Fly machines again after an edit changed how to start them.

        A file that fails stays queued, and the others still get their turn.
        """
        self._actor.require_worker()
        for file in await self._store.relaunched_files():
            try:
                await self.reanalyze(file)
            except Exception:
                logger.exception("Could not analyze %s with its new launches; will retry", file.sha256)

    async def attach(
        self,
        build_id: int,
        request: IngestRequest,
        *,
        primary: bool = True,
        publication: SchematicPublication | None = None,
    ) -> IngestedSchematic:
        """Ingest a file and record it against a build that already exists."""
        ingested = await self.ingest(request)
        await self.record(build_id, ingested, request, primary=primary, publication=publication)
        return ingested

    async def record(
        self,
        build_id: int,
        ingested: IngestedSchematic,
        request: IngestRequest,
        *,
        primary: bool = True,
        publication: SchematicPublication | None = None,
    ) -> int:
        """Attach an already-analyzed file to an existing build and return its attachment ID.

        Submission forms can ingest first to obtain measurements, then call this after saving the
        build. This method does not analyze the file again.
        """
        return await self._store.record_analysis(
            build_id,
            ingested.sha256,
            ingested.analysis,
            primary=primary,
            original_filename=request.filename,
            publication=publication,
            launches=request.launches or None,
        )

    async def public_overview(self, build_id: int) -> tuple[int, StoredSchematic | None]:
        return await self._store.public_overview(build_id)

    async def list_for_build(self, build_id: int) -> list[StoredSchematic]:
        rows = await self._store.list_for_build(build_id)
        actor = self._actor
        if isinstance(actor, WorkerActor):
            return rows
        visible = [row for row in rows if row.publication.is_public or row.may_license(actor.linked_account_id)]
        if (
            len(visible) == len(rows)
            or not (
                await self._permissions.check(
                    actor, BUILD_SCHEMATIC_VIEW_PRIVATE, BUILD_SCHEMATIC_DOWNLOAD_PRIVATE, mode="any"
                )
            ).allowed
        ):
            return visible
        return rows

    async def list_public_for_build(self, build_id: int) -> list[StoredSchematic]:
        """Return only explicitly published, non-withdrawn attachments."""
        return [
            schematic for schematic in await self._store.list_for_build(build_id) if schematic.publication.is_public
        ]

    async def list_public_page(
        self,
        build_id: int,
        *,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 50,
        sort: AttachmentListSort = AttachmentListSort.ID,
    ) -> Page[StoredSchematic]:
        """Return a page of attachments allowed by their publication policy.

        Load all attachments for the build, filter them, then slice the result in memory. Build-level
        access must be checked by the caller.
        """
        return collection_page(
            await self.list_public_for_build(build_id),
            selector=selector,
            sort=sort,
            identifier=lambda row: row.id,
            display_key=lambda row: (),
            key_types=(),
            page_size=page_size,
        )

    async def public_download(self, build_id: int, schematic_id: int) -> PublicSchematicDownload:
        """Return original bytes only through an attachment's explicit publication policy."""
        stored = await self._store.get_for_build(build_id, schematic_id)
        if stored is None or not stored.publication.is_public_downloadable:
            raise SchematicNotFoundError
        content = await self._store.get_file(stored.file_sha256)
        if content is None:
            raise SchematicNotFoundError
        license_ = stored.publication.license
        if license_ is None:
            # `SchematicPublication` rejects a public attachment without a license, so a
            # row reaching here means persistence bypassed the domain constructor.
            msg = "A publicly downloadable schematic carries no license."
            raise DataIntegrityError(msg, context={"build_id": build_id, "schematic_id": schematic_id})
        return PublicSchematicDownload(
            content=content,
            schematic=stored,
            license=license_,
            source_format=stored.analysis.metrics.source_format,
        )

    async def public_view(self, build_id: int, schematic_id: int) -> bytes:
        """Return a public attachment for the 3D viewer, even if it is not downloadable.

        Pre-1.13 files are converted first, because the browser's engine reads most of their blocks as stone.
        https://github.com/Schem-at/Nucleation/issues/83
        """
        stored, content = await self._public_file(build_id, schematic_id)
        if stored.analysis.metrics.source_format is not SchematicFormat.LEGACY_SCHEMATIC:
            return content
        self._require_available()
        self._refuse_poisoned(stored.file_sha256)
        with self._quarantining(stored.file_sha256, operation="convert", stored=stored):
            converted, _ = await self._analyzer.convert(content, target=SchematicFormat.SPONGE_SCHEM)
        return converted

    async def _public_file(self, build_id: int, schematic_id: int) -> tuple[StoredSchematic, bytes]:
        stored = await self._store.get_for_build(build_id, schematic_id)
        if stored is None or not stored.publication.is_public:
            raise SchematicNotFoundError
        content = await self._store.get_file(stored.file_sha256)
        if content is None:
            raise SchematicNotFoundError
        return stored, content

    async def featured_for_build(self, build_id: int) -> StoredSchematic | None:
        """Return this build's primary attachment, used for previews, conversion, and timing."""
        stored = await self._store.get_featured(build_id)
        if stored is None or stored.publication.is_public:
            return stored
        actor = self._actor
        if isinstance(actor, WorkerActor) or stored.may_license(actor.linked_account_id):
            return stored
        access = await self._permissions.check(
            actor, BUILD_SCHEMATIC_VIEW_PRIVATE, BUILD_SCHEMATIC_DOWNLOAD_PRIVATE, mode="any"
        )
        return stored if access.allowed else None

    async def find_duplicates(
        self, ingested: IngestedSchematic, *, scope: DuplicateScope = ALL_BUILDS
    ) -> list[DuplicateCandidate]:
        """Rank earlier submissions that are identical to or resemble an upload.

        Matching file digests produce the identical tier. Matching shape fingerprints from the same
        analyzer version identify the same structure under translation or rotation and produce the
        structural-match tier. Despite that tier's name, the coarser structural fingerprint only
        shortlists candidates; it does not establish a match.

        Structural hashes and metric ranges form a shortlist for pairwise comparisons, ordered by
        metric similarity. Those comparisons can produce a structural-match or near result.

        The comparison count and remaining time budget limit that second pass. Worker errors are
        logged and skipped, so the result can be partial.
        """
        self._require_available()
        analysis = ingested.analysis
        found: dict[int, DuplicateCandidate] = {}

        # Establish byte identity and shape matches without loading the candidate files.
        file_matches = await self._store.find_file_matches(
            ingested.sha256,
            scope=scope,
            limit=25,
        )
        for stored in file_matches:
            _retain_better(found, _duplicate_candidate(stored, tier="identical", distance=0.0))

        # No fingerprint or metric match can displace an identical file.
        if len(found) >= self._duplicates.result_limit:
            return _rank_duplicates(found.values(), self._duplicates.result_limit)

        shape_matches = await self._store.find_fingerprint_matches(
            analysis.fingerprints.shape,
            preset=FingerprintPreset.SHAPE,
            analyzer_version=analysis.analyzer_version,
            scope=scope,
            limit=25,
        )
        for stored in shape_matches:
            if stored.file_sha256 != ingested.sha256:
                _retain_better(found, _duplicate_candidate(stored, tier="structural-match", distance=0.0))

        if self._duplicates.max_comparisons == 0:
            return _rank_duplicates(found.values(), self._duplicates.result_limit)

        # Shortlist remaining candidates before spending the native comparison budget.
        structural_matches = await self._store.find_fingerprint_matches(
            analysis.fingerprints.structural,
            preset=FingerprintPreset.STRUCTURAL,
            analyzer_version=analysis.analyzer_version,
            scope=scope,
            limit=25,
        )
        metric_matches = await self._store.find_metric_neighbours(
            analysis.metrics,
            tolerance=self._duplicates.metric_tolerance,
            scope=scope,
            limit=25,
        )
        fuzzy_by_schematic = {
            stored.id: stored
            for stored in (*structural_matches, *metric_matches)
            if stored.build_id not in found and stored.file_sha256 != ingested.sha256
        }
        if not fuzzy_by_schematic:
            return _rank_duplicates(found.values(), self._duplicates.result_limit)
        fuzzy = sorted(fuzzy_by_schematic.values(), key=lambda stored: _metric_distance(analysis, stored))

        with anyio.move_on_after(self._duplicates.total_timeout_seconds) as budget:
            left = await self._store.get_file(ingested.sha256)
            if left is None:
                return _rank_duplicates(found.values(), self._duplicates.result_limit)

            # Several builds can attach the same file. Compare the bytes only once.
            comparisons: dict[str, SchematicComparison] = {}
            for stored in fuzzy[: self._duplicates.max_comparisons]:
                comparison = comparisons.get(stored.file_sha256)
                if comparison is None:
                    comparison = await self._compare_candidate(ingested, left, stored, budget.deadline)
                    if comparison is None:
                        continue
                    comparisons[stored.file_sha256] = comparison
                if comparison.identical:
                    tier: DuplicateTier = "structural-match"
                elif comparison.footprint_distance <= self._duplicates.near_distance:
                    tier = "near"
                else:
                    continue
                _retain_better(
                    found,
                    _duplicate_candidate(
                        stored,
                        tier=tier,
                        distance=comparison.footprint_distance,
                        detail=comparison.summary,
                    ),
                )

        return _rank_duplicates(found.values(), self._duplicates.result_limit)

    async def _compare_candidate(
        self, ingested: IngestedSchematic, left: bytes, stored: StoredSchematic, deadline: float
    ) -> SchematicComparison | None:
        try:
            right = await self._store.get_file(stored.file_sha256)
            if right is None:
                return None
            remaining = deadline - anyio.current_time()
            if remaining <= 0:
                return None
            return await self._analyzer.compare(
                left,
                right,
                preset=FingerprintPreset.SHAPE,
                timeout_seconds=remaining,
            )
        except SquidError:
            logger.warning(
                "Could not compare schematic %s with candidate %s; returning partial duplicate results.",
                ingested.sha256,
                stored.file_sha256,
                exc_info=True,
                extra={
                    "squid.build.id": stored.build_id,
                    "squid.schematic.format": ingested.analysis.metrics.source_format.value,
                    "squid.schematic.operation": "compare",
                },
            )
            return None

    async def prepare_render(self, build_id: int) -> RenderPreparation:
        """Prepare a fresh, cached, or skipped preview through the preview service."""
        return await self._preview_service.prepare_render(build_id)

    def render_recipe(
        self,
        *,
        width: int | None = None,
        height: int | None = None,
        yaw: float | None = None,
        pitch: float | None = None,
        zoom: float | None = None,
    ) -> RenderRequest:
        """Return configured preview framing with the caller's overrides applied."""
        return self._preview_service.render_recipe(
            width=width,
            height=height,
            yaw=yaw,
            pitch=pitch,
            zoom=zoom,
        )

    async def render_now(self, build_id: int, *, request: RenderRequest | None = None) -> RenderedSchematic:
        """Return a preview for this request without publishing or storing a new render."""
        return await self._preview_service.render_now(build_id, request=request)

    async def explain_render_skip(self, stored: StoredSchematic) -> RenderSkipReason | None:
        """Return the current skip reason without starting the renderer, or None if eligible."""
        return await self._preview_service.explain_render_skip(stored)

    async def publish_fresh_preview(self, render: FreshRender, url: str, object_key: str) -> StoredRender | None:
        """Persist and publish a fresh preview if its source attachment is still featured."""
        self._actor.require_worker()
        return await self._preview_service.publish_fresh_preview(render, url, object_key)

    async def reserve_preview_object(self, render: FreshRender, object_key: str) -> PreviewObjectReservation:
        """Reserve durable ownership before the transport uploads generated preview bytes."""
        self._actor.require_worker()
        return await self._preview_service.reserve_preview_object(render, object_key)

    async def mark_preview_object_ready(self, reservation: PreviewObjectReservation) -> None:
        """Record readiness after the caller verifies the reserved upload."""
        self._actor.require_worker()
        await self._preview_service.mark_preview_object_ready(reservation)

    async def cleanup_preview_objects(self, *, retention_hours: int = 24, limit: int = 50) -> int:
        """Reclaim old generated objects only after all durable references disappear."""
        self._actor.require_worker()
        return await self._preview_service.cleanup_preview_objects(retention_hours=retention_hours, limit=limit)

    async def publish_cached_preview(self, render: CachedRender) -> bool:
        """Publish a cached preview if its source attachment is still featured."""
        self._actor.require_worker()
        return await self._preview_service.publish_cached_preview(render)

    async def render_content(self, recipe_hash: str, *, max_bytes: int = 8 * 1024 * 1024) -> bytes:
        """Return one registered PNG preview from private object storage."""
        return await self._preview_service.render_content(recipe_hash, max_bytes=max_bytes)

    @contextlib.contextmanager
    def _quarantining(
        self,
        sha256: str,
        *,
        operation: str,
        stored: StoredSchematic | None = None,
    ) -> Generator[None]:
        """Remember a digest when its operation crashes a worker, then propagate the error.

        The shared set lasts for this service instance and is also checked by preview operations.
        """
        try:
            yield
        except SchematicWorkerCrashedError:
            self._poisoned.add(sha256)
            fields = _log_fields(stored, operation) if stored is not None else {"squid.schematic.operation": operation}
            logger.warning(
                "The schematic worker crashed during %s; the file is quarantined on this instance.",
                operation,
                extra=fields,
            )
            raise

    def _refuse_poisoned(self, sha256: str) -> None:
        """Refuse a digest that has already crashed a worker during this service's lifetime."""
        if sha256 in self._poisoned:
            msg = "This file has already crashed the schematic engine on this instance."
            raise InvalidSchematicError(
                msg,
                context={"sha256": sha256},
                end_user_action="Re-export the schematic and try again.",
            )

    async def convert(self, build_id: int, request: ConvertRequest) -> tuple[bytes, tuple[VersionLossEntry, ...]]:
        """Re-encode the featured schematic and optionally target a Minecraft data version.

        Return the converted bytes and the engine's report of fidelity losses.
        """
        self._require_available()
        stored = await self._store.get_featured(build_id)
        if stored is None:
            raise SchematicNotFoundError(context={"build_id": build_id}, public_context={"build_id": build_id})

        actor = self._actor
        is_uploader = actor.linked_account_id is not None and actor.linked_account_id == stored.uploaded_by_account_id
        if not stored.publication.is_public_downloadable and not is_uploader and not isinstance(actor, WorkerActor):
            await self._permissions.require(actor, BUILD_SCHEMATIC_DOWNLOAD_PRIVATE)
        self._refuse_poisoned(stored.file_sha256)
        data = await self._store.get_file(stored.file_sha256)
        if data is None:
            msg = "The stored schematic file is missing."
            raise SchematicNotFoundError(msg, context={"sha256": stored.file_sha256})

        data_version = request.target_version
        if isinstance(data_version, str):
            version_label = data_version
            data_version = await self._versions.data_version_for(version_label)
            if data_version is None:
                msg = "That Minecraft version has no known data version."
                raise InvalidSchematicError(
                    msg,
                    context={"version": version_label},
                    public_context={"version": version_label},
                    end_user_action="Pick a Java version the bot knows, or give a data version directly.",
                )

        with self._quarantining(stored.file_sha256, operation="convert", stored=stored):
            return await self._analyzer.convert(data, target=request.target_format, data_version=data_version)

    async def measure_door(self, build_id: int, schematic_id: int, control: Vector3) -> DoorCycle:
        """Time a public schematic's door using the lever or button at `control`, and keep the result.

        This is for doors whose control Squid cannot pick by itself. The build's own timing stays as it is.
        """
        await self._permissions.require(self._actor, BUILD_SCHEMATIC_MEASURE_TIMING)
        self._require_available()
        stored, data = await self._public_file(build_id, schematic_id)
        self._refuse_poisoned(stored.file_sha256)
        with self._quarantining(stored.file_sha256, operation="detect_door", stored=stored):
            door = await self._analyzer.detect_door(
                data, source_format=stored.analysis.metrics.source_format, control=control
            )
        if door.cycle is None or not door.cycle.timed:
            raise InvalidSchematicError(
                tr(t"schematics-door-not-timed = Squid could not time the door with this control."),
                end_user_action=tr(t"schematics-door-not-timed-action = Try another lever or button."),
                developer_action=door.reason,
            )
        await self._store.record_door_cycle(stored.id, door.cycle, engine_version=door.engine_version)
        return door.cycle

    def _vet(self, data: bytes, *, filename: str) -> SchematicFormat:
        """Check upload and inflation budgets, then infer a supported format.

        The native analyzer validates the schematic structure after these checks succeed.
        """
        if len(data) > self._limits.max_upload_bytes:
            raise SchematicTooLargeError(actual=len(data), limit=self._limits.max_upload_bytes, measure="file size")

        inflated_size_at_most(data, self._limits.max_inflated_bytes)

        source_format = sniff_schematic_format(
            data, filename_hint=filename, max_sniff_bytes=self._limits.max_sniff_bytes
        )
        if source_format is None:
            raise InvalidSchematicError(context={"filename": filename})
        return source_format

    def _require_available(self) -> None:
        if not self._available:
            raise SchematicSupportUnavailableError


def summarise_losses(losses: Sequence[VersionLossEntry], *, limit: int = 10) -> Text:
    """Render a fidelity-loss report with one • line per entry, at most `limit` entries long."""
    if not losses:
        return Text("No fidelity loss reported.")
    lines = [
        md(t"• **{loss.severity.capitalize()}** `{loss.path or loss.kind}` — {loss.detail}") for loss in losses[:limit]
    ]
    if len(losses) > limit:
        lines.append(Text(f"• …and {len(losses) - limit} more."))
    return Text.join("\n", lines)


def _log_fields(stored: StoredSchematic, operation: str) -> dict[str, str | int]:
    """The structured fields every schematic-operation log line here carries."""
    return {
        "squid.build.id": stored.build_id,
        "squid.schematic.format": stored.analysis.metrics.source_format.value,
        "squid.schematic.operation": operation,
    }


def _duplicate_candidate(
    stored: StoredSchematic,
    *,
    tier: DuplicateTier,
    distance: float,
    detail: str | None = None,
) -> DuplicateCandidate:
    return DuplicateCandidate(
        build_id=stored.build_id,
        schematic_id=stored.id,
        tier=tier,
        footprint_distance=distance,
        detail=detail,
    )


def _retain_better(found: dict[int, DuplicateCandidate], candidate: DuplicateCandidate) -> None:
    existing = found.get(candidate.build_id)
    if existing is None or candidate.rank < existing.rank:
        found[candidate.build_id] = candidate


def _rank_duplicates(candidates: Iterable[DuplicateCandidate], limit: int) -> list[DuplicateCandidate]:
    return sorted(candidates, key=lambda candidate: (candidate.rank, candidate.build_id))[:limit]


def _metric_distance(current: SchematicAnalysis, stored: StoredSchematic) -> float:
    """Give the most similar metric candidate the scarce worker slots first."""
    left = current.metrics
    right = stored.analysis.metrics
    block_scale = max(left.block_count, right.block_count, 1)
    score = abs(left.block_count - right.block_count) / block_scale
    left_dimensions = sorted((left.dimensions.width, left.dimensions.height, left.dimensions.length))
    right_dimensions = sorted((right.dimensions.width, right.dimensions.height, right.dimensions.length))
    for left_extent, right_extent in zip(left_dimensions, right_dimensions, strict=True):
        score += abs(left_extent - right_extent) / max(left_extent, right_extent, 1)
    return score
