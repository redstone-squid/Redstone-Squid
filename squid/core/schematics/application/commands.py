"""Schematic request objects, built the same way by the bot, the API, and the worker."""

from dataclasses import dataclass
from typing import Literal

from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.media.domain.framing import PREVIEW_RATIO
from squid.core.schematics.domain.models import PREVIEW_RENDER_WIDTH, SchematicFormat, Vector3
from squid.core.schematics.domain.values import RgbaColor
from squid_i18n import md_tr


@dataclass(frozen=True, slots=True)
class IngestRequest:
    """A schematic upload awaiting analysis."""

    data: bytes
    filename: str
    with_lattice: bool = True


@dataclass(frozen=True, slots=True)
class ConvertRequest:
    """Convert to a format and optionally a numeric data version or a Java release label."""

    target_format: SchematicFormat
    target_version: int | str | None = None


MIN_RENDER_EXTENT = 64
MAX_RENDER_EXTENT = 4096
"""Pixel bounds shared by all callers, limiting image allocations in the render worker."""


@dataclass(frozen=True, slots=True)
class RenderRequest:
    """Camera and framing for one headless render.

    The defaults produce the build's preview: an isometric view on a transparent background,
    which reads correctly against both Discord themes, in the website's preview frame. The camera
    fits the build's silhouette rather than its bounding sphere, so a thin door fills the frame
    instead of floating in empty air; the cost is that the scale varies with the camera angle.
    """

    width: int = PREVIEW_RENDER_WIDTH
    height: int = round(PREVIEW_RENDER_WIDTH / PREVIEW_RATIO)
    projection: Literal["orthographic", "perspective"] = "orthographic"
    sphere_fit: bool = False
    yaw: float | None = None
    pitch: float | None = None
    zoom: float | None = None
    background: RgbaColor = RgbaColor(0.0, 0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        for axis, extent in (("width", self.width), ("height", self.height)):
            if not MIN_RENDER_EXTENT <= extent <= MAX_RENDER_EXTENT:
                minimum = MIN_RENDER_EXTENT
                maximum = MAX_RENDER_EXTENT
                raise ValidationError(
                    md_tr(
                        t"schematics-pixels = Render {axis} must be between {minimum} and {maximum} pixels.",
                    )
                )
        if self.zoom is not None and self.zoom <= 0:
            msg = tr(t"schematics-zoom-positive = Render zoom must be positive.")
            raise ValidationError(msg)

    def recipe_fields(self) -> tuple[object, ...]:
        """Return the values that identify this render for cache-key purposes."""
        return (
            self.width,
            self.height,
            self.projection,
            self.sphere_fit,
            self.yaw,
            self.pitch,
            self.zoom,
            self.background.as_tuple(),
        )


@dataclass(frozen=True, slots=True)
class SimulationRequest:
    """An input actuation and the positions to observe during simulation.

    input_position selects a lever or button explicitly. With None, the adapter first looks for a
    single usable Insign input annotation, then for a single lever or button. Ambiguous controls
    raise AmbiguousSimulationInputError rather than selecting one arbitrarily.
    """

    input_position: Vector3 | None = None
    watch_positions: tuple[Vector3, ...] = ()
    """Blocks to observe without actuating them during the simulation."""
    max_ticks: int = 200
    """Maximum simulated ticks before the run ends as a safety budget."""
