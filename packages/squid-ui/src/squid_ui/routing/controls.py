"""Colon-delimited control IDs backed by the shared routing engine.

Routes identify actions across restarts; handlers still authorize each interaction.
Aliases accept old IDs while id() always emits the canonical format. For example,
`Route("edit:build:{build_id:int}").id(build_id=5)` produces `edit:build:5`.
Each segment is a literal or one parameter; parameter values cannot contain colons.
Use a stored record key for richer state.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from squid_ui.errors import LayoutInvariantError
from squid_ui.routing.pattern import Converter as Converter
from squid_ui.routing.pattern import RoutePattern

MAX_ROUTE_ID_LENGTH = 100
# RoutePattern supplies the string converter for the chosen separator.
CONVERTERS: dict[str, Converter] = {
    "int": Converter("int", r"\d+", int, str),
}


@dataclass(frozen=True, slots=True)
class RouteRef:
    """A control destination the host's router dispatches, so it still works after a restart.

    `Endpoint.bind` and `Route.bind` build one with validated arguments. The handler authorizes each press.
    """

    route_id: str
    in_place_id: str | None = None
    """The ID that asks for the result in place, for routes that support the choice."""

    def in_place(self) -> RouteRef:
        """The same destination, showing what it opens where the control is."""
        if self.in_place_id is None:
            message = f"route {self.route_id!r} cannot open in place"
            raise ValueError(message)
        return RouteRef(self.in_place_id)


@dataclass(frozen=True, slots=True)
class Route(RoutePattern):
    """A control route with aliases and the portable 100-character ID limit."""

    converter_types: Mapping[str, Converter] = field(
        default_factory=lambda: CONVERTERS, kw_only=True, repr=False, hash=False
    )

    def id(self, /, **params: object) -> str:
        """Build a canonical ID, rejecting values that do not fit the transport."""
        route_id = self.build(**params)
        if len(route_id) > MAX_ROUTE_ID_LENGTH:
            message = (
                f"route {self.format!r} built a {len(route_id)}-character id, over the {MAX_ROUTE_ID_LENGTH} budget"
            )
            raise LayoutInvariantError(message)
        return route_id

    def bind(self, /, **params: object) -> RouteRef:
        """Fix the parameters now, for a control that goes to this route when used."""
        return RouteRef(self.id(**params))


__all__ = ["CONVERTERS", "Converter", "Route", "RouteRef"]
