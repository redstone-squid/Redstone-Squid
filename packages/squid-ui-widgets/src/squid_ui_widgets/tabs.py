"""Mounted tabs with independent reactive selection state."""

from collections.abc import Callable, Iterable
from typing import override

import squid_ui as ui
from squid_reactivity import computed
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.content.text import Text, TextLike
from squid_ui.interactions import ActionEvent
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.drivers import ComponentDriver, FormValues, TransitionHandler
from squid_ui_widgets.machines.tabs import Tab as Tab
from squid_ui_widgets.machines.tabs import Tabs as TabsMachine
from squid_ui_widgets.machines.tabs import TabsControls as TabsControls
from squid_ui_widgets.machines.tabs import TabsState as TabsState
from squid_ui_widgets.navigation import Selection, scope


class Tabs[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    ComponentDriver[TabsState, RenderTargetT, ContextT]
):
    """Show a selector above the selected tab's content and notify on selection changes.

    On Discord, up to five tabs share one button row. Six or more use a select menu. A lone
    tab shows its label as a heading. The optional title goes above the selector. Only the
    selected tab renders, so a component in a tab runs `on_load` when that tab is first
    shown. Back steps opened inside a tab stay with it while another tab is selected.

    Pass a function as ``tabs`` when the set of tabs depends on reactive state. It runs
    during render, so return components made earlier. A selection survives while its tab
    exists, and comes back if the tab does.

    A restored ``initial_state`` takes precedence while its tab still exists.
    ``machine`` exposes the configuration and pure transitions. ``machine_state``
    holds the current, nonpersistent selection.
    """

    @property
    @override
    def machine(self) -> TabsMachine[RenderTargetT, ContextT]:
        """The pure definition used by this component."""
        return self._definition

    @computed
    def _definition(self) -> TabsMachine[RenderTargetT, ContextT]:
        tabs = self._entries
        return TabsMachine(
            tabs() if callable(tabs) else tabs,
            key=self._key,
            initial=self._initial,
            title=self._title,
            layout=self._layout,
        )

    @property
    def selected(self) -> str:
        """The key of the tab being shown."""
        return self.machine.current(self.machine_state).key

    def __init__(
        self,
        tabs: Iterable[ui.Conditional[Tab[RenderTargetT, ContextT]]]
        | Callable[[], Iterable[ui.Conditional[Tab[RenderTargetT, ContextT]]]],
        *,
        key: str,
        initial: str | None = None,
        title: TextLike | None = None,
        initial_state: TabsState | None = None,
        layout: Callable[[TabsControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]] | None = None,
        on_change: TransitionHandler[TabsState, ContextT] | None = None,
    ) -> None:
        self._entries = tabs if callable(tabs) else tuple(tabs)
        self._key = key
        self._initial = initial
        self._title = None if title is None else Text(title)
        self._layout = layout
        # A function's tabs may not be readable yet. No tab has an empty key, so the first is shown.
        if callable(tabs):
            initial_state = initial_state or TabsState(initial or "")
        elif initial_state is None or initial_state.selected not in self.focus_targets():
            initial_state = self.machine.initial_state
        super().__init__(lambda: self._definition, initial=initial_state, on_change=on_change)

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        selected = self.selected
        ui.provide(scope, (*ui.use(scope, default=()), Selection(self, selected, lambda: self.selected)))
        return super().render()

    @override
    async def _dispatch(
        self,
        event: ActionEvent[ContextT],
        action_name: str,
        *,
        values: tuple[str, ...] = (),
        submitted: FormValues | None = None,
    ) -> None:
        # Report the tab the reader left, even if the selected one had disappeared.
        self.machine_state = TabsState(self.selected)
        await super()._dispatch(event, action_name, values=values, submitted=submitted)

    def focus_targets(self) -> frozenset[str]:
        return frozenset(tab.key for tab in self.machine.tabs)

    def focus(self, target: str) -> None:
        """Select a tab without invoking the user-action callback."""
        if target not in self.focus_targets():
            message = f"Unavailable tab: {target!r}"
            raise ValueError(message)
        self.machine_state = TabsState(target)
