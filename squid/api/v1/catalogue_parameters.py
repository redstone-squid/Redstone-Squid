"""Query parameters shared by catalogue queries and exports."""

from typing import Annotated

from litestar.di import NamedDependency
from litestar.params import QueryParameter
from pydantic import SkipValidation

from squid.core.filters import MeasurementBounds
from squid.core.schematics.domain.flight import Flight

BlockBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive bound in blocks.")]
PistonBound = Annotated[
    int | None,
    QueryParameter(
        ge=0, description="Inclusive bound on normal and sticky pistons. Only flying machines have a count."
    ),
]
VolumeBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive volume bound in cubic blocks.")]
LenientParam = Annotated[
    bool, QueryParameter(description="Read a q the grammar rejects as plain words instead of failing.")
]
FlightParam = Annotated[
    Flight | None,
    QueryParameter(description="The directions a flying machine must be able to fly in. It may do more."),
]
SpeedBound = Annotated[
    float | None,
    QueryParameter(
        ge=0,
        description="Inclusive speed bound in blocks per second. Only flying machines have one. "
        "Only their movements that fit every bound on speed, push limit and pinhole size count.",
    ),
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
    speed_min: SpeedBound = None,
    speed_max: SpeedBound = None,
    push_limit_min: BlockBound = None,
    push_limit_max: BlockBound = None,
    pinhole_size_min: BlockBound = None,
    pinhole_size_max: BlockBound = None,
    piston_count_min: PistonBound = None,
    piston_count_max: PistonBound = None,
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
        ("speed", speed_min, speed_max),
        ("push_limit", push_limit_min, push_limit_max),
        ("pinhole_size", pinhole_size_min, pinhole_size_max),
        ("piston_count", piston_count_min, piston_count_max),
    )
    return tuple((name, low, high) for name, low, high in bounds if low is not None or high is not None)
