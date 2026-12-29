"""Detach portable controls from certified pages and bind them for each owner.

Alternate placements keep their chosen bindings because correspondence can
remap their keys. Generated navigation and custom rules own their bindings.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from squid_ui import scene
from squid_ui.authoring.presentations import Alternatives
from squid_ui.authoring.semantic import (
    Action,
    Actions,
    Choices,
    EntityPicker,
    FallbackContent,
    FormTrigger,
    Press,
    RoutedSelection,
    Toggle,
)
from squid_ui.content.text import TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions import ActionBinding, ActionMode
from squid_ui.interactions.choices import SelectionWindow
from squid_ui.interactions.ownership import Controlled
from squid_ui.native import NativeTraits
from squid_ui.paths import Path, encode
from squid_ui.planning.allocation import AllocationSelection, AllocationSnapshot, RegionPages
from squid_ui.planning.composition import OccurrenceId, SemanticOccurrence
from squid_ui.planning.control_bindings import (
    ProjectedControl,
    action_binding,
    choice_binding,
    entity_binding,
    form_binding,
    toggle_binding,
)
from squid_ui.planning.identity import CacheStats, IdentityCache
from squid_ui.planning.interaction_handlers import RouteSelection, SelectChoices, SelectEntityFallback
from squid_ui.planning.offers.navigation import control_key, grouped_control_key
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.result import PlanResult, prepare_bindings
from squid_ui.planning.semantic_index import SemanticGraph
from squid_ui.routing import RouteRef


@dataclass(frozen=True, slots=True)
class ActionSlot:
    """Keep only the control key and the presentation choices needed for binding."""

    key: str
    toggle_label: TextLike = ""
    guard_path: Path | None = None
    entity_fallback: bool = False
    window: SelectionWindow | None = None


@dataclass(frozen=True, slots=True)
class ActionGroupSlot:
    key: str
    mode: ActionMode
    routes: Mapping[str, ActionSlot]


@dataclass(frozen=True, slots=True)
class ControlTable:
    """A document's portable controls by key, and grouped controls' route aliases.

    Actions under an alternate placement are excluded: their chosen binding stays on the page.
    """

    by_key: Mapping[str, ProjectedControl]
    groups: Mapping[str, Mapping[str, str]]

    @classmethod
    def of(cls, graph: SemanticGraph[Any, Any]) -> ControlTable:
        by_key: dict[str, ProjectedControl] = {}
        groups: dict[str, dict[str, str]] = {}
        for reference, unit in graph.units.items():
            if not isinstance(unit.value, Action | Choices | Toggle | FormTrigger | EntityPicker):
                continue
            match unit.value:
                case Action(destination=RouteRef()) | Choices(selection=RoutedSelection()):
                    # The host's router dispatches these, so there is nothing to rebind.
                    continue
                case _:
                    pass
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
                by_key[key] = unit.value
                if (
                    isinstance(unit.value, Action)
                    and unit.parent is not None
                    and isinstance(graph.units[unit.parent].value, Actions)
                ):
                    group = SemanticOccurrence(OccurrenceId(unit.parent.keys), graph, unit.parent)
                    groups.setdefault(grouped_control_key(group), {})[encode(reference.keys[-1])] = key
        return cls(MappingProxyType(by_key), MappingProxyType(groups))

    def route(self, slot: ActionSlot, key: str) -> ActionBinding:
        control = self.by_key[slot.key]
        assert isinstance(control, Action) and isinstance(control.destination, Press)
        return action_binding(key, control.label, control.destination)


@dataclass(frozen=True, slots=True)
class DetachedPage[BodyT: scene.Body]:
    """A certified page with slots for the current controls.

    The result keeps the bindings no slot can describe, such as alternate placements
    and framework controls, along with resources. Nothing is frontend-bound.
    """

    result: PlanResult[BodyT]
    slots: Mapping[str, ActionSlot | ActionGroupSlot]

    @classmethod
    def detach(cls, result: PlanResult[BodyT], controls: ControlTable) -> DetachedPage[BodyT]:
        slots: dict[str, ActionSlot | ActionGroupSlot] = {}
        kept: dict[str, ActionBinding] = {}
        forms = dict(result.form_bindings)
        for key, binding in result.bindings.items():
            if isinstance(binding.handler, RouteSelection):
                aliases = controls.groups.get(key)
                if aliases is None or not all(aliases.get(route) in controls.by_key for route in binding.routes):
                    kept[key] = binding
                    continue
                # Framework grouped controls carry per-action policy in their routes.
                if binding.guard is not None or binding.busy is not None or binding.record is not None or binding.label:
                    message = "grouped action template has unexpected dispatch policy"
                    raise LayoutInvariantError(message)
                slots[key] = ActionGroupSlot(
                    key, binding.mode, MappingProxyType({route: ActionSlot(aliases[route]) for route in binding.routes})
                )
            elif (control := controls.by_key.get(key)) is not None:
                if isinstance(control, FormTrigger):
                    del forms[key]
                slots[key] = ActionSlot(
                    key,
                    guard_path=binding.guard_path,
                    window=binding.handler.window
                    if isinstance(binding.handler, SelectChoices) and binding.handler.preserve_hidden
                    else None,
                    toggle_label=binding.label if isinstance(control, Toggle) else "",
                    entity_fallback=isinstance(binding.handler, SelectEntityFallback),
                )
            else:
                kept[key] = binding
        return cls(
            replace(result, bindings=MappingProxyType(kept), form_bindings=MappingProxyType(forms)),
            MappingProxyType(slots),
        )

    def bind(self, controls: ControlTable, request: PlanRequest[BodyT, Any, Any]) -> PlanResult[BodyT]:
        """Fill the slots from current controls and bind every handler for the request's frontend."""
        bindings = dict(self.result.bindings)
        forms = dict(self.result.form_bindings)
        for key, slot in self.slots.items():
            match slot:
                case ActionSlot():
                    match controls.by_key[key]:
                        case Action(label=label, destination=Press() as press):
                            bindings[key] = action_binding(key, label, press)
                        case Toggle() as toggle:
                            bindings[key] = toggle_binding(key, toggle, slot.toggle_label)
                        case Choices(selection=Controlled() as selection) as choices:
                            bindings[key] = choice_binding(
                                key, choices, selection, slot.window, guard_path=slot.guard_path
                            )
                        case EntityPicker() as picker:
                            bindings[key] = entity_binding(key, picker, fallback=slot.entity_fallback)
                        case FormTrigger() as trigger:
                            bindings[key], forms[key] = form_binding(key, trigger, request.target.capabilities)
                case ActionGroupSlot():
                    routes = MappingProxyType(
                        {route: controls.route(target, route) for route, target in slot.routes.items()}
                    )
                    bindings[key] = ActionBinding(slot.key, RouteSelection(routes), slot.mode, routes=routes)
        return prepare_bindings(
            replace(self.result, bindings=MappingProxyType(bindings), form_bindings=MappingProxyType(forms)), request
        )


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
        """Start a fresh page cache for a changed callback generation."""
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
