"""Navigate nested destinations with either a ComponentDriver or RouteDriver."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from string.templatelib import Template

from squid_i18n import Text as TextExpression
from squid_ui.authoring.semantic import (
    Action,
    Actions,
    Choices,
    ControlOverflow,
    DocumentLike,
    LayoutNode,
    RoutedAction,
    RoutedChoices,
)
from squid_ui.content.text import TextLike
from squid_ui.factories import actions as build_actions
from squid_ui.factories import choice, heading, stack
from squid_ui.target_types import RenderTarget
from squid_ui_widgets._actions import destination_key
from squid_ui_widgets._content import ContentLike, normalize_content, require_key, slug
from squid_ui_widgets.drivers import ComponentDriver, FormValues, MachineControls


class _Missing:
    __slots__ = ()


_MISSING = _Missing()


@dataclass(frozen=True, slots=True, init=False)
class MenuEntry[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """One menu destination, optionally containing a nested submenu.

    Use MenuEntry(label, content, key=...) or MenuEntry(key, label, content). Omitting
    key derives it from the label; supply an explicit key if labels may change.
    Sibling keys must be unique.
    """

    key: str
    label: TextLike
    content: tuple[LayoutNode[RenderTargetT, ContextT], ...]
    entries: tuple[MenuEntry[RenderTargetT, ContextT], ...]

    def __init__(
        self,
        key_or_label: TextLike,
        label_or_content: ContentLike[RenderTargetT, ContextT],
        content: ContentLike[RenderTargetT, ContextT] | _Missing = _MISSING,
        *,
        key: str | None = None,
        entries: Iterable[MenuEntry[RenderTargetT, ContextT]] = (),
    ) -> None:
        if isinstance(content, _Missing):
            resolved_key = slug(key_or_label) if key is None else key
            label = key_or_label
            raw_content = label_or_content
        else:
            if key is not None:
                message = "MenuEntry's keyed form takes the key as its first argument"
                raise TypeError(message)
            if not isinstance(key_or_label, str):
                message = "MenuEntry's keyed form requires a string key"
                raise TypeError(message)
            resolved_key = key_or_label
            label = label_or_content
            raw_content = content
        require_key(resolved_key, name="MenuEntry.key")
        if not isinstance(label, str | TextExpression | Template):
            message = "MenuEntry.label must be text"
            raise TypeError(message)
        child_entries = tuple(entries)
        if any(not isinstance(entry, MenuEntry) for entry in child_entries):
            message = "MenuEntry.entries must contain MenuEntry instances"
            raise TypeError(message)
        object.__setattr__(self, "key", resolved_key)
        object.__setattr__(self, "label", TextExpression(label))
        object.__setattr__(self, "content", normalize_content(raw_content, name=f"MenuEntry {resolved_key!r}.content"))
        object.__setattr__(self, "entries", child_entries)


@dataclass(frozen=True, slots=True)
class MenuState:
    """Serializable drill-down path for :class:`Menu`."""

    path: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MenuControls[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """The open destination and the controls for moving through the menu in this render.

    `current` is None at the top level. `entries` are the open destination's children.
    Controls that do not apply, such as Back at the top level, are None.
    """

    machine: Menu[RenderTargetT, ContextT]
    path: tuple[str, ...]
    current: MenuEntry[RenderTargetT, ContextT] | None
    entries: tuple[MenuEntry[RenderTargetT, ContextT], ...]
    _driver: MachineControls[RenderTargetT, ContextT]

    @property
    def content(self) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
        return self._driver.content(self.current.content) if self.current is not None else ()

    def open(self, key: str) -> Action[ContextT] | RoutedAction:
        """Build a button for one child destination."""
        entry = next((entry for entry in self.entries if entry.key == key), None)
        if entry is None:
            raise KeyError(key)
        return self._driver.action(entry.label, f"open:{key}", key=f"{self.machine.key}.open.{key}", navigation=True)

    def destinations(self) -> Actions[ContextT] | Choices[ContextT] | RoutedChoices | None:
        """Offer the children as buttons, or as one picker when there are more than five."""
        if not self.entries:
            return None
        if len(self.entries) <= 5:
            return build_actions(
                *(self.open(entry.key) for entry in self.entries),
                key=f"{self.machine.key}.destinations",
                overflow=ControlOverflow.WRAP,
            )
        return self._driver.choices(
            tuple(choice(entry.label, key=entry.key) for entry in self.entries),
            "open",
            key=f"{self.machine.key}.destinations",
            selected=(),
            minimum=1,
            maximum=1,
            placeholder=self.current.label if self.current is not None else self.machine.title,
            navigation=True,
        )

    def back(self) -> Action[ContextT] | RoutedAction | None:
        return (
            self._driver.action(self._driver.chrome.back, "back", key=f"{self.machine.key}.back", navigation=True)
            if self.path
            else None
        )

    def home(self) -> Action[ContextT] | RoutedAction | None:
        """Return to the top level from two or more levels down."""
        if len(self.path) < 2:
            return None
        return self._driver.action(self._driver.chrome.home, "home", key=f"{self.machine.key}.home", navigation=True)

    def close(self) -> Action[ContextT] | RoutedAction | None:
        if not self.machine.show_close:
            return None
        return self._driver.action(self._driver.chrome.close, "close", key=f"{self.machine.key}.close", navigation=True)

    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        """Place the title and destination above its content, children, then Back, Home and Close."""
        navigation = (self.back(), self.home(), self.close())
        return stack(
            heading(self.machine.title),
            heading(self.current.label, level=3) if self.current is not None else None,
            *self.content,
            self.destinations(),
            build_actions(*navigation, key=f"{self.machine.key}.chrome", overflow=ControlOverflow.WRAP)
            if any(navigation)
            else None,
        )


type MenuLayout[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = Callable[
    [MenuControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]
]


class Menu[RenderTargetT: RenderTarget = RenderTarget, ContextT = object]:
    """Show a destination's content and offer its child destinations.

    MenuState stores the path of selected entry keys. Back removes the last key; Home
    returns to the top level. ``build_component`` creates the local driver and makes Close
    finish its presentation when show_close is enabled. RouteDriver can instead carry the path in routed controls.
    Pass `layout` to place the controls yourself.
    """

    def __init__(
        self,
        title: TextLike,
        entries: Iterable[MenuEntry[RenderTargetT, ContextT]],
        *,
        key: str = "menu",
        initial: Iterable[str] = (),
        show_close: bool = False,
        layout: MenuLayout[RenderTargetT, ContextT] | None = None,
    ) -> None:
        title = TextExpression(title)
        self.layout = layout
        self.key = require_key(key, name="Menu.key")
        self.show_close = show_close
        self.title = title
        self.entries = tuple(entries)
        self._validate_entries(self.entries, where="Menu.entries")
        initial_path = tuple(initial)
        known, _current, _entries = self._resolve_path(initial_path)
        if known != initial_path:
            message = f"Menu path contains unknown entry {initial_path[len(known)]!r}"
            raise ValueError(message)
        self._initial_state = MenuState(initial_path)

    @property
    def initial_state(self) -> MenuState:
        """Return the validated initial drill-down path."""
        return self._initial_state

    def build_component(
        self, *, initial: MenuState | None = None
    ) -> ComponentDriver[MenuState, RenderTargetT, ContextT]:
        """Build the in-memory shell, with Close ending its mount."""
        if initial is None:
            return ComponentDriver(self, finish_actions=("close",))
        return ComponentDriver(self, initial=initial, finish_actions=("close",))

    @staticmethod
    def _validate_entries[EntryTargetT: RenderTarget, EntryContextT = object](
        entries: tuple[MenuEntry[EntryTargetT, EntryContextT], ...], *, where: str
    ) -> None:
        """Require unique sibling keys throughout the menu tree."""
        keys = [entry.key for entry in entries]
        if len(set(keys)) != len(keys):
            message = f"{where} keys must be unique: {keys!r}"
            raise ValueError(message)
        for entry in entries:
            Menu._validate_entries(entry.entries, where=f"{where}.{entry.key}")

    def _resolve_path(
        self, path: tuple[str, ...]
    ) -> tuple[
        tuple[str, ...], MenuEntry[RenderTargetT, ContextT] | None, tuple[MenuEntry[RenderTargetT, ContextT], ...]
    ]:
        """Follow a path as far as its entries exist, returning that part, its entry and its children.

        A stored path can name an entry that has since been removed.
        """
        entries = self.entries
        current: MenuEntry[RenderTargetT, ContextT] | None = None
        for depth, key in enumerate(path):
            child = next((entry for entry in entries if entry.key == key), None)
            if child is None:
                return path[:depth], current, entries
            current, entries = child, child.entries
        return path, current, entries

    def transition(
        self,
        state: MenuState,
        action: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> MenuState:
        """Navigate to a child, parent, or the menu root."""
        del submitted
        path, _current, entries = self._resolve_path(state.path)
        if action == "back":
            return MenuState(path[:-1])
        if action == "home":
            return MenuState()
        destination = destination_key(action, "open", values)
        if destination is None:
            return state
        if destination not in {entry.key for entry in entries}:
            return state
        return MenuState((*path, destination))

    def render(
        self, state: MenuState, controls: MachineControls[RenderTargetT, ContextT]
    ) -> DocumentLike[RenderTargetT, ContextT]:
        """Render the current destination and navigation chrome."""
        path, current, entries = self._resolve_path(state.path)
        view = MenuControls(self, path, current, entries, controls)
        return self.layout(view) if self.layout is not None else view.render()
