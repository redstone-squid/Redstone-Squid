"""Public schematic metadata representations."""

from datetime import datetime
from typing import Literal, Self, override

from pydantic import BaseModel, ConfigDict, Field, model_validator

from squid.api.v1.schemas import FromDomain
from squid.core.schematics.application.attachments import SchematicSharing, StoredSchematic
from squid.core.schematics.application.video import VideoInteraction, VideoRenderRequest
from squid.core.schematics.application.video_service import VideoStatus
from squid.core.schematics.domain import SchematicDimensions
from squid.core.schematics.domain.flight import Launch
from squid.core.schematics.domain.models import SchematicLicense
from squid.core.schematics.domain.values import Vector3


class SchematicSize(FromDomain[SchematicDimensions]):
    """A schematic bounding-box size."""

    model_config = ConfigDict(extra="forbid")

    width: int
    height: int
    depth: int

    @classmethod
    @override
    def from_domain(cls, dimensions: SchematicDimensions, /) -> Self:
        return cls(width=dimensions.width, height=dimensions.height, depth=dimensions.length)


class SchematicBlockCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block: str
    """Namespaced block ID without its state, e.g. `minecraft:redstone_wire`."""
    count: int


class SchematicBlocks(BaseModel):
    """The most common blocks, for a breakdown chart."""

    model_config = ConfigDict(extra="forbid")

    top: list[SchematicBlockCount]
    other: int
    """Blocks not in `top`, so `top` and `other` sum to `block_count`."""


_TOP_BLOCKS = 10


class SchematicSharingSummary(BaseModel):
    """Who can use one of a build's schematics, for someone editing the build."""

    model_config = ConfigDict(extra="forbid")

    id: int
    primary: bool
    attached_at: datetime
    format: str
    sharing: SchematicSharing
    license: SchematicLicense | None
    """The license it is or was public under, or null if it never was."""
    can_license: bool
    """Whether the caller may publish it: they supplied it or published it last."""
    download_url: str | None
    """Set while anyone can download the file."""
    launches: tuple[Launch, ...]
    """How to start it if it is a flying machine, as a person wrote it."""

    @classmethod
    def of(cls, schematic: StoredSchematic, account_id: int | None, download_url: str) -> Self:
        assert schematic.attached_at is not None, "a listed schematic has been stored"
        return cls(
            id=schematic.id,
            primary=schematic.is_primary,
            attached_at=schematic.attached_at.to_stdlib(),
            format=schematic.analysis.metrics.source_format.value,
            sharing=schematic.publication.sharing,
            license=schematic.publication.license,
            can_license=schematic.may_license(account_id),
            download_url=download_url if schematic.publication.is_public_downloadable else None,
            launches=schematic.launches,
        )


class SchematicSummary(BaseModel):
    """Allowlisted analysis metadata for one stored build schematic."""

    model_config = ConfigDict(extra="forbid")

    id: int
    primary: bool
    attached_at: datetime
    format: str
    byte_size: int
    dimensions: SchematicSize
    allocated_dimensions: SchematicSize
    block_count: int
    blocks: SchematicBlocks | None
    """Null for files analyzed before block counts were stored."""
    bounding_volume: int
    entity_count: int
    palette_size: int
    source_data_version: int | None
    analyzer_version: str
    analysis_schema_version: int
    license: SchematicLicense | None
    """Null when people may only view it."""
    license_url: str | None
    """The license's page, or null when all rights are reserved."""
    download_url: str | None
    """Null when people may only view it."""
    view_url: str
    """Data for the website's 3D viewer."""

    @classmethod
    def of(cls, schematic: StoredSchematic, /, *, download_url: str, view_url: str) -> Self:
        """Render a published schematic with URLs obtained from the API router.

        Raise ValueError if the schematic is not public.
        """
        analysis = schematic.analysis
        metrics = analysis.metrics
        license = schematic.publication.license
        if not schematic.publication.is_public:
            msg = "Only public schematics can be rendered in the public API."
            raise ValueError(msg)
        assert schematic.attached_at is not None, "a published schematic has been stored"
        by_name = metrics.blocks_by_name()
        top = [SchematicBlockCount(block=name, count=count) for name, count in (by_name or ())[:_TOP_BLOCKS]]
        return cls(
            id=schematic.id,
            primary=schematic.is_primary,
            attached_at=schematic.attached_at.to_stdlib(),
            format=metrics.source_format.value,
            byte_size=metrics.byte_size,
            dimensions=SchematicSize.from_domain(metrics.dimensions),
            allocated_dimensions=SchematicSize.from_domain(metrics.allocated_dimensions),
            block_count=metrics.block_count,
            blocks=None
            if by_name is None
            else SchematicBlocks(top=top, other=metrics.block_count - sum(item.count for item in top)),
            bounding_volume=metrics.bounding_volume,
            entity_count=metrics.entity_count,
            palette_size=metrics.palette_size,
            source_data_version=metrics.source_data_version,
            analyzer_version=analysis.analyzer_version,
            analysis_schema_version=analysis.analysis_schema_version,
            license=license,
            license_url=license.uri if license is not None else None,
            download_url=download_url if schematic.publication.is_public_downloadable else None,
            view_url=view_url,
        )


class DoorCycleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    control: Vector3
    """Position of the lever or button to use, in the schematic's own coordinates."""


class VideoResponse(VideoStatus):
    status_url: str
    download_url: str | None = None

    @classmethod
    def from_status(cls, status: VideoStatus, *, status_url: str, download_url: str) -> Self:
        return cls(
            **status.model_dump(),
            status_url=status_url,
            download_url=download_url if status.status == "succeeded" else None,
        )


class VideoSimulation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    interactions: tuple[VideoInteraction, ...] = (VideoInteraction(tick=20),)


class VideoCamera(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["fixed", "orbit"] = "orbit"
    yaw: float = Field(default=45, ge=-360, le=360)
    pitch: float = Field(default=30, ge=-90, le=90)
    zoom: float = Field(default=1, gt=0, le=16)
    orbit_degrees: float = Field(default=180, ge=-360, le=360)


class VideoCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    width: int = Field(default=640, ge=64, le=1280, multiple_of=2, strict=True)
    height: int = Field(default=360, ge=64, le=720, multiple_of=2, strict=True)
    fps: int = Field(default=30, ge=1, le=30, strict=True)
    duration_ticks: int = Field(default=120, ge=1, le=200, strict=True)
    simulation: VideoSimulation = Field(default_factory=VideoSimulation)
    camera: VideoCamera = Field(default_factory=VideoCamera)

    @model_validator(mode="after")
    def validate_recipe(self) -> Self:
        self.to_request()
        return self

    def to_request(self) -> VideoRenderRequest:
        return VideoRenderRequest(
            width=self.width,
            height=self.height,
            fps=self.fps,
            duration_ticks=self.duration_ticks,
            simulation_enabled=self.simulation.enabled,
            interactions=(
                self.simulation.interactions
                if self.simulation.enabled or "interactions" in self.simulation.model_fields_set
                else ()
            ),
            yaw=self.camera.yaw,
            pitch=self.camera.pitch,
            zoom=self.camera.zoom,
            orbit_degrees=self.camera.orbit_degrees if self.camera.mode == "orbit" else 0,
        )
