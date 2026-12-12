"""Measurement bounds shared by catalogue queries and exports."""

from typing import Annotated

from litestar.params import QueryParameter

BlockBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive bound in blocks.")]
VolumeBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive volume bound in cubic blocks.")]
TickBound = Annotated[
    int | None, QueryParameter(ge=0, description="Inclusive duration bound in game ticks (20 per second).")
]
