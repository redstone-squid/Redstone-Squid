"""Match the components that a render describes with the instances that keep their state."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from squid_ui.paths import ComponentPath
from squid_ui.runtime.definition import AnyComponent, Description

if TYPE_CHECKING:
    from squid_ui.runtime.tree import IncrementalRender

type _Instance = tuple[AnyComponent, Mapping[str, object]]
"""An instance and the arguments it has."""


class ChildInstances:
    """The instances behind the components that renders create, by placement.

    Renders change them before anything is delivered, so this also keeps what `revert` puts back.
    """

    def __init__(self) -> None:
        self._live: dict[ComponentPath, _Instance] = {}
        self._delivered: dict[ComponentPath, _Instance] = {}
        self.assigning = False
        """Whether arguments are being replaced, which the current render already accounts for."""

    def resolve(
        self, path: ComponentPath, description: Description[Any, Any], incremental: IncrementalRender[Any, Any]
    ) -> AnyComponent:
        """Return the instance at this place with the described arguments, creating it if there is none."""
        live, current = self._live.get(path, (None, {}))
        arguments = description.arguments
        if live is None or type(live) is not description.component:
            live = description.create()
        elif changed := {
            name: value for name, value in arguments.items() if current[name] is not value and current[name] != value
        }:
            self._assign(live, changed)
            incremental.force_inside(path)
        self._live[path] = live, arguments
        return live

    def deliver(self, components: Mapping[ComponentPath, AnyComponent]) -> None:
        """Keep the instances in the delivered tree and let go of the rest."""
        self._live = {path: placed for path, placed in self._live.items() if components.get(path) is placed[0]}
        self._delivered = dict(self._live)

    def revert(self) -> None:
        """Undo what renders since the last delivery changed."""
        for live, arguments in self._delivered.values():
            self._assign(live, arguments)
        self._live = dict(self._delivered)

    def _assign(self, live: AnyComponent, arguments: Mapping[str, object]) -> None:
        self.assigning = True
        try:
            live._arguments.assign(live, arguments)
        finally:
            self.assigning = False
