"""Event adapters emitted by semantic lowering.

Controlled handlers delegate state changes and acknowledgement to the author's
callback. Uncontrolled handlers acknowledge first, update presentation state, and
invalidate the mounted view. Dataclass fields let cached plans reconstruct these
adapters with the current render's callbacks and state.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Self, cast, override

from squid_ui.authoring.semantic import (
    ChoiceOwnership,
    Controlled,
    Details,
    EntityOwnership,
    ItemOwnership,
    NavOwnership,
    Toggle,
    Uncontrolled,
)
from squid_ui.content.entity import EntityRef, EntityType
from squid_ui.content.text import TextLike
from squid_ui.interactions import (
    ActionBinding,
    ActionEvent,
    ChoiceEvent,
    EntityEvent,
    EntitySelectionEvent,
    NavigateEvent,
    OpenEvent,
    PressEvent,
    ScaleEvent,
    SelectionEvent,
    ToggleEvent,
)
from squid_ui.interactions.choices import SelectionWindow
from squid_ui.interactions.forms import FormSpec
from squid_ui.interactions.handlers import _HandlerBinder, _HandlerComposition
from squid_ui.interactions.ownership import bind_ownership
from squid_ui.paths import Key, Path
from squid_ui.planning.structure import disclosure_state
from squid_ui.presentation_state import PresentationState

if TYPE_CHECKING:
    from squid_ui.runtime.histories import HistoryRecorder


@dataclass(frozen=True, slots=True)
class _CommitHandler[CommitT: _HandlerComposition](_HandlerComposition):
    """Adapt a frontend event to a shared semantic commit operation."""

    commit: CommitT

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        commit = binder.composition(self.commit)
        return replace(self, commit=commit) if commit is not self.commit else self


@dataclass(frozen=True, slots=True)
class PresentForm[ContextT = object](_HandlerComposition):
    spec: FormSpec[ContextT]
    """A presentable spec, which carries the submission handler and action mode."""
    key: str
    label: TextLike
    record: HistoryRecorder | None

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        spec = binder.form_spec(self.spec)
        return replace(self, spec=spec) if spec is not self.spec else self

    async def __call__(self, event: PressEvent[ContextT]) -> None:
        # The responder API erases invocation context at the frontend boundary.
        await event.present_form(cast(FormSpec, self.spec), key=self.key, label=self.label, record=self.record)


@dataclass(frozen=True, slots=True)
class ChoiceCommit[ContextT = object](_HandlerComposition):
    ownership: ChoiceOwnership[ContextT]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        ownership = bind_ownership(self.ownership, binder)
        return replace(self, ownership=ownership) if ownership is not self.ownership else self

    async def commit(self, event: ActionEvent[ContextT], selected: tuple[Key, ...]) -> None:
        await self.ownership.on_change(ChoiceEvent[ContextT, Key].from_selection(event, self.ownership.value, selected))


@dataclass(frozen=True, slots=True)
class ChooseChoice[ContextT = object](_CommitHandler[ChoiceCommit[ContextT]]):
    """Toggle one choice from a button. A single-choice press replaces the selection."""

    key: Key
    maximum: int
    owner: Path
    selected: bool | None
    """None for a command that keeps no selection."""

    async def __call__(self, event: PressEvent[ContextT]) -> None:
        previous = self.commit.ownership.value
        if self.selected:
            selected = tuple(key for key in previous if key != self.key)
        else:
            selected = (self.key,) if self.maximum == 1 else (*previous, self.key)
        await self.commit.commit(event, selected)


@dataclass(frozen=True, slots=True)
class SelectChoices[ContextT = object](_CommitHandler[ChoiceCommit[ContextT]]):
    options: Mapping[str, Key]
    """The key of each option, by the text a frontend submits for it."""
    window: SelectionWindow
    minimum: int
    maximum: int
    available: bool
    preserve_hidden: bool

    async def __call__(self, event: SelectionEvent[ContextT]) -> None:
        if not self.available:
            return
        previous = self.commit.ownership.value if self.preserve_hidden else ()
        keys = {str(key): key for key in previous}
        if self.maximum == 1:
            if not event.values and not self.window.visible.issuperset(keys):
                return
            keys.clear()
        selected = self.window.replace(tuple(keys), event.values)
        if selected is not None and self.minimum <= len(selected) <= self.maximum:
            keys |= self.options
            await self.commit.commit(event, tuple(keys[name] for name in selected))


@dataclass(frozen=True, slots=True)
class EntityCommit[ContextT = object](_HandlerComposition):
    ownership: EntityOwnership[ContextT]
    entity_type: EntityType
    minimum: int
    maximum: int

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        ownership = bind_ownership(self.ownership, binder)
        return replace(self, ownership=ownership) if ownership is not self.ownership else self

    async def commit(self, event: ActionEvent[ContextT], selected: tuple[EntityRef, ...]) -> None:
        if not self.minimum <= len(selected) <= self.maximum or len(set(selected)) != len(selected):
            return
        if any(not self.entity_type.supports(ref.kind) for ref in selected):
            return
        await self.ownership.on_change(EntityEvent[ContextT].from_selection(event, self.ownership.value, selected))


@dataclass(frozen=True, slots=True)
class SelectEntities[ContextT = object](_CommitHandler[EntityCommit[ContextT]]):
    async def __call__(self, event: EntitySelectionEvent[ContextT]) -> None:
        await self.commit.commit(event, event.values)


@dataclass(frozen=True, slots=True)
class SelectEntityFallback[ContextT = object](_CommitHandler[EntityCommit[ContextT]]):
    by_key: Mapping[str, EntityRef]

    async def __call__(self, event: SelectionEvent[ContextT]) -> None:
        if all(key in self.by_key for key in event.values):
            await self.commit.commit(event, tuple(self.by_key[key] for key in event.values))


@dataclass(frozen=True, slots=True)
class ItemCommit[ContextT = object](_HandlerComposition):
    ownership: ItemOwnership[ContextT]
    state_key: str
    session: PresentationState

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        ownership = bind_ownership(self.ownership, binder)
        return replace(self, ownership=ownership) if ownership is not self.ownership else self

    async def commit(self, event: ActionEvent[ContextT], opened: str | None) -> None:
        match self.ownership:
            case Controlled(on_change=on_change):
                await on_change(event.recast(OpenEvent, opened=opened))
            case Uncontrolled():
                await event.acknowledge()
                self.session.set_node_value(self.state_key, opened)
                event.invalidate()


@dataclass(frozen=True, slots=True)
class CloseItem[ContextT = object](_CommitHandler[ItemCommit[ContextT]]):
    async def __call__(self, event: PressEvent[ContextT]) -> None:
        await self.commit.commit(event, None)


@dataclass(frozen=True, slots=True)
class FocusItem[ContextT = object](_CommitHandler[ItemCommit[ContextT]]):
    async def __call__(self, event: SelectionEvent[ContextT]) -> None:
        await self.commit.commit(event, event.values[0] if event.values else None)


@dataclass(frozen=True, slots=True)
class NavigationCommit[ContextT = object](_HandlerComposition):
    ownership: NavOwnership[ContextT]
    state_key: str
    session: PresentationState

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        ownership = bind_ownership(self.ownership, binder)
        return replace(self, ownership=ownership) if ownership is not self.ownership else self

    async def commit(self, event: ActionEvent[ContextT], destination: str) -> None:
        match self.ownership:
            case Controlled(on_change=on_change):
                await on_change(event.recast(NavigateEvent, destination))
            case Uncontrolled():
                await event.acknowledge()
                self.session.set_node_value(self.state_key, destination)
                event.invalidate()


@dataclass(frozen=True, slots=True)
class SelectDestination[ContextT = object](_CommitHandler[NavigationCommit[ContextT]]):
    async def __call__(self, event: SelectionEvent[ContextT]) -> None:
        if event.values:
            await self.commit.commit(event, event.values[0])


@dataclass(frozen=True, slots=True)
class GoToDestination[ContextT = object](_CommitHandler[NavigationCommit[ContextT]]):
    key: str

    async def __call__(self, event: PressEvent[ContextT]) -> None:
        await self.commit.commit(event, self.key)


@dataclass(frozen=True, slots=True)
class ToggleDetails[ContextT = object](_HandlerComposition):
    node: Details[Any, ContextT]
    state_key: str
    open: bool
    session: PresentationState

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        def bind_node() -> Details[Any, ContextT]:
            ownership = bind_ownership(self.node.open, binder)
            return replace(self.node, open=ownership) if ownership is not self.node.open else self.node

        node = binder.cached(self.node, bind_node)
        return replace(self, node=node) if node is not self.node else self

    async def __call__(self, event: PressEvent[ContextT]) -> None:
        match self.node.open:
            case Controlled(on_change=on_change):
                await on_change(event.recast(OpenEvent, opened=not self.open))
            case Uncontrolled():
                await event.acknowledge()
                self.session.set_node_value(
                    self.state_key, not disclosure_state(self.node, self.state_key, self.session)
                )
                event.invalidate()


@dataclass(frozen=True, slots=True)
class PickScalePoint[ContextT = object](_HandlerComposition):
    """Report a rating's choice as its integer point; clearing the choice reports nothing."""

    on_change: Callable[[ScaleEvent[ContextT]], Awaitable[None]]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        on_change = binder.callback(self.on_change)
        return replace(self, on_change=on_change) if on_change is not self.on_change else self

    async def __call__(self, event: ChoiceEvent[ContextT, int]) -> None:
        if event.selected:
            await self.on_change(event.recast(ScaleEvent, event.selected[0]))


@dataclass(frozen=True, slots=True)
class FlipToggle[ContextT = object](_HandlerComposition):
    node: Toggle[ContextT]
    on: bool

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        def bind_node() -> Toggle[ContextT]:
            ownership = bind_ownership(self.node.on, binder)
            return replace(self.node, on=ownership) if ownership is not self.node.on else self.node

        node = binder.cached(self.node, bind_node)
        return replace(self, node=node) if node is not self.node else self

    async def __call__(self, event: PressEvent[ContextT]) -> None:
        await self.node.on.on_change(event.recast(ToggleEvent, not self.on))


@dataclass(frozen=True, slots=True)
class RouteSelection(_HandlerComposition):
    routes: Mapping[str, ActionBinding]

    @override
    def _bind_handlers(self, binder: _HandlerBinder) -> Self:
        routes = binder.actions(self.routes)
        return replace(self, routes=routes) if routes is not self.routes else self

    async def __call__(self, event: SelectionEvent) -> None:
        binding = self.routes.get(event.values[0]) if len(event.values) == 1 else None
        if binding is not None:
            await binding.handler(event.recast(PressEvent))
