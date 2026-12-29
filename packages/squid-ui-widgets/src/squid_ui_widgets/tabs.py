"""Mounted tabs with independent reactive selection state."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import KW_ONLY
from typing import override

import squid_ui as ui
from squid_reactivity import computed
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.content.text import TextLike
from squid_ui.interactions import ActionEvent
from squid_ui.target_types import RenderTarget
from squid_ui_widgets.drivers import FormValues, MachineComponent, TransitionEvent, TransitionHandler
from squid_ui_widgets.machines.tabs import Tab as Tab
from squid_ui_widgets.machines.tabs import Tabs as TabsMachine
from squid_ui_widgets.machines.tabs import TabsControls as TabsControls
from squid_ui_widgets.machines.tabs import TabsState as TabsState
from squid_ui_widgets.navigation import Selection, scope


class Tabs[RenderTargetT: RenderTarget = RenderTarget, ContextT = object](
    MachineComponent[TabsState, RenderTargetT, ContextT]
):
    """Show a selector above the selected tab's content and notify on selection changes.

    On Discord, up to five tabs share one button row. Six or more use a select menu. A lone
    tab shows its label as a heading. The optional title goes above the selector. Only the
    selected tab renders, so a component in a tab runs `on_load` when that tab is first
    shown. Back steps opened inside a tab stay with it while another tab is selected.

    Pass a function as ``tabs`` when the set of tabs depends on reactive state. It runs
    during render, so return components made earlier. A selection survives while its tab
    exists, and comes back if the tab does.

    ``machine`` exposes the configuration and pure transitions. ``machine_state``
    holds the current, nonpersistent selection.
    """

    tabs: (
        Sequence[ui.Conditional[Tab[RenderTargetT, ContextT]]]
        | Callable[[], Iterable[ui.Conditional[Tab[RenderTargetT, ContextT]]]]
    )
    _: KW_ONLY
    key: str
    initial: str | None = None
    title: TextLike | None = None
    layout: Callable[[TabsControls[RenderTargetT, ContextT]], DocumentLike[RenderTargetT, ContextT]] | None = None
    on_change: TransitionHandler[TabsState, ContextT] | None = None

    @property
    @override
    def machine(self) -> TabsMachine[RenderTargetT, ContextT]:
        """The pure definition used by this component."""
        return self._definition

    @computed
    def _definition(self) -> TabsMachine[RenderTargetT, ContextT]:
        return TabsMachine(
            self.tabs() if callable(self.tabs) else self.tabs,
            key=self.key,
            initial=self.initial,
            title=self.title,
            layout=self.layout,
        )

    @property
    def selected(self) -> str:
        """The key of the tab being shown."""
        return self.machine.current(self.machine_state).key

    @override
    def setup(self) -> None:
        # A function's tabs may not be readable yet. No tab has an empty key, so the first is shown.
        self.machine_state = TabsState(self.initial or "") if callable(self.tabs) else self.machine.initial_state

    @override
    def render(self) -> DocumentLike[RenderTargetT, ContextT]:
        selected = self.selected
        ui.provide(scope, (*ui.use(scope, default=()), Selection(self, selected, lambda: self.selected)))
        return super().render()

    @override
    async def _transitioned(self, event: TransitionEvent[TabsState, ContextT]) -> None:
        if self.on_change is not None:
            await self.on_change(event)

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
