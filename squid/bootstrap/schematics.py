"""Assemble schematic services that submit work to the durable queue."""

from dataclasses import dataclass, field

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.config import SchematicConfig
from squid.core.actors import Actor
from squid.core.artifacts import ArtifactStore
from squid.core.media.domain.framing import PREVIEW_RATIO
from squid.core.permissions.application import PermissionService
from squid.core.schematics.application import (
    RenderRequest,
    SchematicJobService,
    SchematicPreviewService,
    SchematicService,
)
from squid.core.schematics.application.duplicates import DuplicateDetectionPolicy
from squid.core.schematics.application.preview_storage import SchematicPreviewStorage
from squid.core.schematics.application.storage import SchematicStorageService
from squid.core.schematics.application.video_service import SchematicVideoService
from squid.core.schematics.domain.models import SchematicLimits
from squid.core.schematics.infrastructure.durable import QueuedSchematicAnalyzer
from squid.core.schematics.infrastructure.resource_pack import ResourcePackLoader
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.versions.application.services import VersionService


@dataclass(frozen=True, slots=True)
class SchematicResources:
    """Schematic state that outlives one invocation.

    `poisoned` holds digests that crashed a worker during this process's lifetime.
    """

    resource_pack: ResourcePackLoader | None
    render_capable: bool
    poisoned: set[str] = field(default_factory=set)

    @classmethod
    def create(cls, config: SchematicConfig, *, render_capable: bool = False) -> SchematicResources:
        """Attach a resource-pack loader when this process may render.

        When `render_capable` and rendering is enabled or a pack is configured, the
        loader lets this process prepare render requests and serve the pack to browser
        viewers. Native rendering still runs in the dedicated worker process.
        """
        pack_configured = config.render_pack_path is not None or config.render_pack_url is not None
        if not (render_capable and (config.render_enabled or config.video_enabled or pack_configured)):
            return cls(None, render_capable)
        loader = ResourcePackLoader(
            path=config.render_pack_path,
            url=str(config.render_pack_url) if config.render_pack_url is not None else None,
            expected_sha256=config.render_pack_sha256,
            cache_dir=config.render_cache_dir,
        )
        return cls(loader, render_capable)

    async def aclose(self) -> None:
        if self.resource_pack is not None:
            await self.resource_pack.aclose()


def create_schematic_service(
    config: SchematicConfig,
    artifacts: ArtifactStore,
    jobs: SchematicJobService,
    resources: SchematicResources,
    *,
    versions: VersionService,
    uow_factory: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    permissions: PermissionService,
    actor: Actor,
) -> SchematicService:
    """Build a schematic service, acting for `actor`, that submits work to the durable queue."""
    analyzer = QueuedSchematicAnalyzer(jobs, artifacts, config)
    resource_pack = resources.resource_pack
    render_capable = resources.render_capable
    store = SchematicStorageService(artifacts, uow_factory=uow_factory, actor=actor)
    previews = SchematicPreviewService(
        analyzer,
        store,
        SchematicPreviewStorage(artifacts, uow_factory=uow_factory),
        actor=actor,
        engine_installed=config.enabled,
        poisoned=resources.poisoned,
        render_enabled=config.render_enabled and render_capable,
        resource_pack=resource_pack,
        render_request=RenderRequest(
            width=config.render_width,
            height=round(config.render_width / PREVIEW_RATIO),
            background=config.render_background,
        ),
        render_max_block_count=config.render_max_block_count,
        render_max_bounding_volume=config.render_max_bounding_volume,
    )
    return SchematicService(
        analyzer,
        store,
        versions,
        previews=previews,
        permissions=permissions,
        limits=SchematicLimits(
            max_upload_bytes=config.max_upload_bytes,
            max_inflated_bytes=config.max_inflated_bytes,
            max_allocated_volume=config.max_allocated_volume,
            max_axis_length=config.max_axis_length,
        ),
        engine_installed=config.enabled,
        duplicates=DuplicateDetectionPolicy(
            metric_tolerance=config.duplicate_metric_tolerance,
            near_distance=config.duplicate_near_distance,
            max_comparisons=config.duplicate_max_comparisons,
            result_limit=config.duplicate_result_limit,
            total_timeout_seconds=config.duplicate_total_timeout_seconds,
        ),
        videos=SchematicVideoService(
            jobs,
            artifacts,
            store,
            resource_pack,
            permissions=permissions,
            enabled=config.enabled and config.video_enabled and render_capable,
            max_blocks=config.render_max_block_count,
            max_volume=config.render_max_bounding_volume,
            public_base_url=str(config.render_public_base_url) if config.render_public_base_url else None,
            actor=actor,
        ),
        poisoned=resources.poisoned,
        actor=actor,
    )
