"""Query parameters shared by catalogue queries and exports."""

from typing import Annotated

from litestar.di import NamedDependency
from litestar.params import QueryParameter
from pydantic import SkipValidation

from squid.core.filters import MeasurementBounds

BlockBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive bound in blocks.")]
VolumeBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive volume bound in cubic blocks.")]
LenientParam = Annotated[
    bool, QueryParameter(description="Read a q the grammar rejects as plain words instead of failing.")
]
TickBound = Annotated[
    int | None, QueryParameter(ge=0, description="Inclusive duration bound in game ticks (20 per second).")
]

Measurements = NamedDependency[SkipValidation[MeasurementBounds]]


def measurement_bounds(
    width_min: BlockBound = None,
    width_max: BlockBound = None,
    height_min: BlockBound = None,
    height_max: BlockBound = None,
    depth_min: BlockBound = None,
    depth_max: BlockBound = None,
    volume_min: VolumeBound = None,
    volume_max: VolumeBound = None,
    opening_time_min: TickBound = None,
    opening_time_max: TickBound = None,
    closing_time_min: TickBound = None,
    closing_time_max: TickBound = None,
    visible_opening_time_min: TickBound = None,
    visible_opening_time_max: TickBound = None,
    visible_closing_time_min: TickBound = None,
    visible_closing_time_max: TickBound = None,
    opening_reset_time_min: TickBound = None,
    opening_reset_time_max: TickBound = None,
    closing_reset_time_min: TickBound = None,
    closing_reset_time_max: TickBound = None,
    length_min: BlockBound = None,
    length_max: BlockBound = None,
    extension_time_min: TickBound = None,
    extension_time_max: TickBound = None,
    retraction_time_min: TickBound = None,
    retraction_time_max: TickBound = None,
    extension_reset_time_min: TickBound = None,
    extension_reset_time_max: TickBound = None,
    retraction_reset_time_min: TickBound = None,
    retraction_reset_time_max: TickBound = None,
) -> MeasurementBounds:
    bounds = (
        ("width", width_min, width_max),
        ("height", height_min, height_max),
        ("depth", depth_min, depth_max),
        ("volume", volume_min, volume_max),
        ("opening_time", opening_time_min, opening_time_max),
        ("closing_time", closing_time_min, closing_time_max),
        ("visible_opening_time", visible_opening_time_min, visible_opening_time_max),
        ("visible_closing_time", visible_closing_time_min, visible_closing_time_max),
        ("opening_reset_time", opening_reset_time_min, opening_reset_time_max),
        ("closing_reset_time", closing_reset_time_min, closing_reset_time_max),
        ("length", length_min, length_max),
        ("extension_time", extension_time_min, extension_time_max),
        ("retraction_time", retraction_time_min, retraction_time_max),
        ("extension_reset_time", extension_reset_time_min, extension_reset_time_max),
        ("retraction_reset_time", retraction_reset_time_min, retraction_reset_time_max),
    )
    return tuple((name, low, high) for name, low, high in bounds if low is not None or high is not None)
