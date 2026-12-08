"""Bind certified pages to one owner's current callbacks.

Certification detaches ordinary semantic actions into slots, so a retained
allocation holds no application callbacks. Presenting a page fills those slots
from the owner's current controls and resolves frontend handlers once. Alternate
placements keep their chosen bindings because their source correspondence can
change keys.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from squid_ui import scene
from squid_ui.authoring.presentations import Alternatives
from squid_ui.authoring.semantic import Action, Actions, FallbackContent
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions import ActionBinding, ActionMode
from squid_ui.interactions.handlers import _ScopedHandler
from squid_ui.native import NativeTraits
from squid_ui.planning.allocation import AllocationSelection, AllocationSnapshot, RegionPages
from squid_ui.planning.composition import OccurrenceId, SemanticOccurrence
from squid_ui.planning.identity import CacheStats, IdentityCache
from squid_ui.planning.interaction_handlers import RouteSelection
from squid_ui.planning.offers.navigation import control_key, grouped_control_key
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.result import PlanResult, prepare_bindings
from squid_ui.planning.semantic_index import SemanticGraph


@dataclass(frozen=True, slots=True)
class ActionSlot:
    """A reference to an ordinary action in the owner's current control snapshot."""

    key: str


@dataclass(frozen=True, slots=True)
class ActionGroupSlot:
    key: str
    mode: ActionMode
    routes: Mapping[str, ActionSlot]


@dataclass(frozen=True, slots=True)
class ControlTable:
    """A document's ordinary actions by control key, and grouped controls' route aliases.

    Actions under an alternate placement are excluded: their chosen binding stays on the page.
    """

    actions: Mapping[str, Action[Any]]
    groups: Mapping[str, Mapping[str, str]]

    @classmethod
    def of(cls, graph: SemanticGraph[Any, Any]) -> ControlTable:
        actions: dict[str, Action[Any]] = {}
        groups: dict[str, dict[str, str]] = {}
        for reference, unit in graph.units.items():
            if not isinstance(unit.value, Action):
                continue
            parent = unit.parent
            while parent is not None:
                ancestor = graph.units[parent]
                if (
                    isinstance(ancestor.value, Alternatives | FallbackContent)
                    or NativeTraits.of(ancestor.value).fallback is not None
                ):
                    break
                parent = ancestor.parent
            else:
                key = control_key(SemanticOccurrence(OccurrenceId(reference.keys), graph, reference))
                actions[key] = unit.value
                if unit.parent is not None and isinstance(graph.units[unit.parent].value, Actions):
                    group = SemanticOccurrence(OccurrenceId(unit.parent.keys), graph, unit.parent)
                    groups.setdefault(grouped_control_key(group), {})[unit.value.key] = key
        return cls(MappingProxyType(actions), MappingProxyType(groups))

    def bind(self, slot: ActionSlot, request: PlanRequest[Any, Any, Any], *, key: str | None = None) -> ActionBinding:
        control = self.actions[slot.key]
        handler = control.on_trigger
        # A grouped route's own key is local; its placement scope follows the control key.
        if (scope := request.presentation.placements.for_key(slot.key)) is not None:
            handler = _ScopedHandler(handler, scope)
        return ActionBinding(
            slot.key if key is None else key,
            handler,
            control.mode,
            guard=control.guard,
            busy=control.busy,
            label=control.label,
            record=control.record,
        )


@dataclass(frozen=True, slots=True)
class DetachedPage[BodyT: scene.Body]:
    """A certified page whose ordinary actions are slots rather than callbacks.

    The result keeps the bindings no slot can describe, such as alternate placements
    and framework controls, along with forms and resources. Nothing is frontend-bound.
    """

    result: PlanResult[BodyT]
    slots: Mapping[str, ActionSlot | ActionGroupSlot]

    @classmethod
    def detach(cls, result: PlanResult[BodyT], controls: ControlTable) -> DetachedPage[BodyT]:
        slots: dict[str, ActionSlot | ActionGroupSlot] = {}
        kept: dict[str, ActionBinding] = {}
        for key, binding in result.bindings.items():
            if isinstance(binding.handler, RouteSelection):
                aliases = controls.groups.get(key)
                if aliases is None or not all(aliases.get(route) in controls.actions for route in binding.routes):
                    kept[key] = binding
                    continue
                # Framework grouped controls carry per-action policy in their routes.
                if binding.guard is not None or binding.busy is not None or binding.record is not None or binding.label:
                    message = "grouped action template has unexpected dispatch policy"
                    raise LayoutInvariantError(message)
                slots[key] = ActionGroupSlot(
                    key, binding.mode, MappingProxyType({route: ActionSlot(aliases[route]) for route in binding.routes})
                )
            elif key in controls.actions:
                slots[key] = ActionSlot(key)
            else:
                kept[key] = binding
        return cls(replace(result, bindings=MappingProxyType(kept)), MappingProxyType(slots))

    def bind(self, controls: ControlTable, request: PlanRequest[BodyT, Any, Any]) -> PlanResult[BodyT]:
        """Fill the slots from current controls and bind every handler for the request's frontend."""
        bindings = dict(self.result.bindings)
        for key, slot in self.slots.items():
            match slot:
                case ActionSlot():
                    bindings[key] = controls.bind(slot, request)
                case ActionGroupSlot():
                    routes = MappingProxyType(
                        {route: controls.bind(target, request, key=route) for route, target in slot.routes.items()}
                    )
                    bindings[key] = ActionBinding(slot.key, RouteSelection(routes), slot.mode, routes=routes)
        return prepare_bindings(replace(self.result, bindings=MappingProxyType(bindings)), request)


@dataclass(frozen=True, slots=True)
class BoundAllocation[BodyT: scene.Body]:
    """One owner's current callbacks over a certified allocation of detached pages.

    A new callback generation gets a new view over the same source. Page turns keep
    this view and its bounded cache of bound pages. Neither changes delivery state.
    """

    source: AllocationSelection[DetachedPage[BodyT]]
    controls: ControlTable
    request: PlanRequest[BodyT, Any, Any] = field(repr=False, compare=False)
    capacity: int = 32
    max_bytes: int = 1024 * 1024
    _cache: IdentityCache[PlanResult[BodyT]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "_cache", IdentityCache[PlanResult[BodyT]](capacity=self.capacity, max_bytes=self.max_bytes)
        )

    def rebind(self, controls: ControlTable, request: PlanRequest[BodyT, Any, Any]) -> BoundAllocation[BodyT]:
        """Keep this view for unchanged controls; otherwise bind the same source afresh."""
        if controls == self.controls:
            return self
        return BoundAllocation(self.source, controls, request, self.capacity, self.max_bytes)

    def cache_snapshot(self) -> CacheStats:
        """Inspect bound-page reuse without exposing cached callbacks."""
        return self._cache.snapshot()

    @property
    def identity(self) -> str:
        return self.source.identity

    @property
    def regions(self) -> Mapping[OccurrenceId, RegionPages]:
        return self.source.regions

    def visible(self, coordinates: Mapping[OccurrenceId, int]) -> Mapping[OccurrenceId, int]:
        return self.source.visible(coordinates)

    def _weight(self, result: PlanResult[BodyT]) -> int:
        # Borrowed application objects behind handlers/providers belong to the owner.
        def binding_weight(binding: ActionBinding) -> int:
            return (
                sys.getsizeof(binding)
                + 128
                + sum(len(key.encode()) + binding_weight(route) for key, route in binding.routes.items())
            )

        # Stored certified pages already own their scenes. An assembled view can
        # stay alive solely through this cache, so charge its encoded size.
        scene_size = 0
        if type(self.source) is not AllocationSnapshot or self.source.assemble_view is not None:
            encoding = result.report.encoding
            assert encoding is not None  # PlanResult associates its scene with the report.
            scene_size = encoding.size
        return (
            scene_size
            + sys.getsizeof(result)
            + 256
            + sum(len(key.encode()) + binding_weight(binding) for key, binding in result.bindings.items())
        )

    def select(self, coordinates: Mapping[OccurrenceId, int] | None = None) -> PlanResult[BodyT]:
        page = self.source.select(coordinates)
        if (cached := self._cache.get(page)) is not None:
            return cached
        bound = page.bind(self.controls, self.request)
        # Failed frontend binding must not publish a partially prepared page.
        self._cache.put(page, bound, weight=self._weight(bound))
        return bound
