"""Query parameters shared by catalogue queries and exports."""

from typing import Annotated

from litestar.params import QueryParameter

BlockBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive bound in blocks.")]
VolumeBound = Annotated[int | None, QueryParameter(ge=0, description="Inclusive volume bound in cubic blocks.")]
LenientParam = Annotated[
    bool, QueryParameter(description="Read a q the grammar rejects as plain words instead of failing.")
]
TickBound = Annotated[
    int | None, QueryParameter(ge=0, description="Inclusive duration bound in game ticks (20 per second).")
]
