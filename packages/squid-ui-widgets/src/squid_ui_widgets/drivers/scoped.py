"""Bind a child machine to the controls of a parent machine."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Self

from squid_ui.authoring.semantic import (
    Action,
    Choice,
    Choices,
    DocumentLike,
    Emphasis,
    FormTrigger,
    LayoutNode,
    List,
    Paginated,
    RoutedAction,
    RoutedChoices,
    Tone,
)
from squid_ui.content.text import TextLike
from squid_ui.interactions.forms import FormLike
from squid_ui.palette import Role
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._actions import MachineKeySegment
from squid_ui_widgets.drivers.contracts import (
    MachineControls,
    StateMachine,
)


@dataclass(frozen=True, slots=True)
class NestedAction:
    """An action namespaced under one validated machine key."""

    key: MachineKeySegment
    action: str

    def __post_init__(self) -> None:
        if not self.action:
            message = "nested action must not be empty"
            raise ValueError(message)

    def encode(self) -> str:
        """Encode the namespaced action for a parent machine."""
        return f"section:{self.key}:{self.action}"

    @classmethod
    def parse(cls, action: str) -> Self | None:
        """Parse an exact nested action, or return `None`."""
        match action.split(":", 2):
            case ["section", raw_key, nested] if nested:
                try:
                    return cls(MachineKeySegment(raw_key), nested)
                except ValueError:
                    return None
            case _:
                return None


class ScopedDriver[StateT, RenderTargetT: RenderTarget, ContextT = object]:
    """Render a child machine with its parent's controls.

    The parent uses NestedAction.parse() to dispatch an action to the child
    identified by its scope. Child controls keep their relative key under that scope.
    """

    def __init__(
        self,
        machine: StateMachine[StateT, RenderTargetT, ContextT],
        parent: MachineControls[RenderTargetT, ContextT],
        *,
        parent_key: str,
        scope: str,
    ) -> None:
        self.machine = machine
        self.parent = parent
        self.parent_key = parent_key
        self.scope = MachineKeySegment(scope, name="ScopedDriver.scope")
        self.chrome = parent.chrome

    def render(self, state: StateT) -> DocumentLike[RenderTargetT, ContextT]:
        return self.machine.render(state, self)

    def _action(self, action: str) -> str:
        """Namespace a child action under its parent scope."""
        return NestedAction(self.scope, action).encode()

    def _key(self, key: str) -> str:
        """Namespace a child control key under its parent scope."""
        key = key.removeprefix(f"{self.machine.key}.")
        return f"{self.parent_key}.{self.scope}.{key}"

    def content(
        self, content: Sequence[LayoutNode[RenderTargetT, ContextT]]
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        """Delegate content validation without changing child identity."""
        return self.parent.content(content)

    def action(
        self,
        label: TextLike,
        action_name: str,
        *,
        key: str,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
        available: bool = True,
        navigation: bool = False,
    ) -> Action[ContextT] | RoutedAction:
        """Delegate a child action through namespaced action and control keys."""
        return self.parent.action(
            label,
            self._action(action_name),
            key=self._key(key),
            tone=tone,
            emphasis=emphasis,
            available=available,
            navigation=navigation,
        )

    def choices(
        self,
        entries: Sequence[Choice],
        action_name: str,
        *,
        key: str,
        selected: tuple[str, ...],
        minimum: int,
        maximum: int,
        placeholder: TextLike | None = None,
        available: bool = True,
        navigation: bool = False,
    ) -> Choices[ContextT] | RoutedChoices:
        """Delegate child choices through namespaced action and control keys."""
        return self.parent.choices(
            entries,
            self._action(action_name),
            key=self._key(key),
            selected=selected,
            minimum=minimum,
            maximum=maximum,
            placeholder=placeholder,
            available=available,
            navigation=navigation,
        )

    def paged[NodeT: List | Paginated[Any, Any]](self, node: NodeT, action_name: str, *, page: int) -> NodeT:
        scoped = replace(node, key=self._key(node.key))
        return self.parent.paged(scoped, self._action(action_name), page=page)

    def form(
        self,
        spec: FormLike[Any],
        action_name: str,
        *,
        key: str,
        label: TextLike,
        tone: Tone | Role = Tone.NEUTRAL,
        emphasis: Emphasis = Emphasis.NORMAL,
    ) -> FormTrigger[ContextT] | RoutedAction:
        """Delegate a child form through namespaced action and control keys."""
        return self.parent.form(
            spec,
            self._action(action_name),
            key=self._key(key),
            label=label,
            tone=tone,
            emphasis=emphasis,
        )
