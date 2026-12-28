"""Switch among keyed tabs through a ComponentDriver or RouteDriver."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from squid_ui.authoring.semantic import (
    Action,
    Choices,
    Conditional,
    ControlOverflow,
    DocumentLike,
    Emphasis,
    LayoutNode,
    is_layout_node,
    omitted,
)
from squid_ui.content.text import Text, TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import choice, heading, stack
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._actions import destination_key
from squid_ui_widgets._content import ContentLike, normalize_content, require_key
from squid_ui_widgets.drivers import FormValues, MachineControls


@dataclass(frozen=True, slots=True, init=False)
class Tab[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """One tab and the content shown while it is selected.

    Pass a function as `content` to build it each time the tab renders, from state
    that changes after the tabs were made.
    """

    key: str
    label: TextLike
    _content: tuple[LayoutNode[RenderTargetT, ContextT], ...] | Callable[[], ContentLike[RenderTargetT, ContextT]]

    def __init__(
        self,
        key: str,
        label: TextLike,
        content: ContentLike[RenderTargetT, ContextT] | Callable[[], ContentLike[RenderTargetT, ContextT]],
    ) -> None:
        label = Text(label)
        require_key(key, name="Tab.key")
        object.__setattr__(self, "key", key)
        object.__setattr__(self, "label", label)
        if not callable(content) or is_layout_node(content):
            content = normalize_content(content, name=f"Tab {key!r}.content")
        object.__setattr__(self, "_content", content)

    @property
    def content(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        if isinstance(self._content, tuple):
            return self._content
        return normalize_content(self._content(), name=f"Tab {self.key!r}.content")


@dataclass(frozen=True, slots=True)
class TabsState:
    """Serializable selection state for :class:`Tabs`."""

    selected: str


class Tabs[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """Describe tab content and deterministic selection transitions.

    TabsState stores the selected tab key; the first tab is the default. RouteDriver
    renders this definition when the host stores selection in routed control IDs.
    """

    def __init__(
        self,
        tabs: Iterable[Conditional[Tab[RenderTargetT, ContextT]]],
        *,
        key: str,
        initial: str | None = None,
        title: TextLike | None = None,
        layout: Callable[[TabsControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]] | None = None,
    ) -> None:
        title = None if title is None else Text(title)
        self.key = require_key(key, name="Tabs.key")
        self.tabs = tuple(tab for tab in tabs if not omitted(tab))
        if not self.tabs:
            message = "Tabs needs at least one tab"
            raise ValueError(message)
        keys = [tab.key for tab in self.tabs]
        if len(set(keys)) != len(keys):
            message = f"Tabs keys must be unique: {keys!r}"
            raise ValueError(message)
        if initial is not None and initial not in keys:
            message = f"Tabs.initial {initial!r} is not one of the tab keys"
            raise ValueError(message)
        self.title = title
        self.layout = layout
        self._initial_state = TabsState(initial or self.tabs[0].key)

    @property
    def initial_state(self) -> TabsState:
        """Return the configured initial selection."""
        return self._initial_state

    def current(self, state: TabsState) -> Tab[RenderTargetT, ContextT]:
        """The selected tab, or the first when the selected one does not exist."""
        return next((tab for tab in self.tabs if tab.key == state.selected), self.tabs[0])

    def transition(
        self,
        state: TabsState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> TabsState:
        """Select a known tab and ignore unrelated actions."""
        del submitted
        selected = destination_key(action, "select", values)
        if selected is None or selected not in {tab.key for tab in self.tabs}:
            return state
        return TabsState(selected)

    def render(
        self, state: TabsState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the selected tab and an adaptive selector."""
        view = TabsControls(self, self.current(state), controls)
        return self.layout(view) if self.layout is not None else view.render()


@dataclass(frozen=True, slots=True)
class TabsControls[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """The selected tab and the controls for switching tabs in this render."""

    machine: Tabs[RenderTargetT, ContextT]
    current: Tab[RenderTargetT, ContextT]
    _driver: MachineControls[RenderTargetT, ContextT]

    @property
    def content(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        return self._driver.content(self.current.content)

    def select(self, key: str) -> Action[ContextT]:
        """Build a button for one tab. The selected tab is disabled."""
        tab = next((tab for tab in self.machine.tabs if tab.key == key), None)
        if tab is None:
            raise KeyError(key)
        active = key == self.current.key
        return self._driver.action(
            tab.label,
            f"select:{key}",
            key=f"{self.machine.key}.{key}",
            available=not active,
            emphasis=Emphasis.STRONG if active else Emphasis.NORMAL,
            navigation=True,
        )

    def menu(self) -> Choices[ContextT]:
        """Offer every tab in a single picker."""
        return self._driver.choices(
            tuple(choice(tab.label, key=tab.key) for tab in self.machine.tabs),
            "select",
            key=self.machine.key,
            selected=(self.current.key,),
            minimum=1,
            maximum=1,
            placeholder=self.current.label,
            navigation=True,
        )

    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Place an adaptive selector above the selected tab, or a lone tab's label as its heading."""
        tabs = self.machine.tabs
        if len(tabs) == 1:
            selector = heading(self.current.label, level=3)
        elif len(tabs) <= 5:
            selector = build_actions(
                *(self.select(tab.key) for tab in tabs), key=self.machine.key, overflow=ControlOverflow.WRAP
            )
        else:
            selector = self.menu()
        return stack(
            heading(self.machine.title) if self.machine.title is not None else None,
            selector,
            *self.content,
        )
