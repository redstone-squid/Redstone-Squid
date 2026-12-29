"""Stack navigation by composition.

`StackNavigator` embeds the child component at the top of its stack, followed by the
Back/Home row and an optional Close control. Pushing a child preserves the previous screen for Back; Home discards
all but the root screen. Each visible child enters the component tree through
direct child composition, so its controls and state use the normal parent-child lifecycle.
"""

from dataclasses import KW_ONLY
from typing import override

import squid_ui as ui
from squid_reactivity import state
from squid_ui.authoring.semantic import LayoutNode
from squid_ui.ext.discord.primitives.nodes import Button, Row
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.interactions import PressEvent
from squid_ui.palette import ActionStyle
from squid_ui.runtime.definition import Component


class StackNavigator[RenderTargetT: ComponentsV2Target = ComponentsV2Target, ContextT = object](
    Component[RenderTargetT, ContextT]
):
    """Show one child at a time. Set show_close to offer explicit presentation dismissal."""

    root: Component[RenderTargetT, ContextT]
    _: KW_ONLY
    show_close: bool = False

    _stack: tuple[Component[RenderTargetT, ContextT], ...] = state(opaque=True)

    @override
    def setup(self) -> None:
        self._stack = (self.root,)

    @property
    def current(self) -> Component[RenderTargetT, ContextT]:
        """Return the child currently visible at the top of the stack."""
        return self._stack[-1]

    @property
    def depth(self) -> int:
        """Return the number of screens currently retained."""
        return len(self._stack)

    def push(self, child: Component[RenderTargetT, ContextT]) -> None:
        """Show ``child``, with Back leading to the current screen."""
        self._stack = (*self._stack, child)

    def pop(self) -> None:
        """Return to the previous screen when one exists."""
        if len(self._stack) > 1:
            self._stack = self._stack[:-1]

    def home(self) -> None:
        """Return to the root screen and discard its descendants."""
        if len(self._stack) > 1:
            self._stack = self._stack[:1]

    @override
    def render(self) -> list[LayoutNode[RenderTargetT, ContextT]]:
        """Render the current child followed by its navigation controls."""
        nodes: list[LayoutNode[RenderTargetT, ContextT]] = [self.current]
        chrome = ui.use(ui.chrome.current)
        controls = [
            Button(label=chrome.back, on_click=self._back, key="__nav_back", disabled=self.depth == 1),
        ]
        if self.depth > 2:
            controls.append(Button(label=chrome.home, on_click=self._home, key="__nav_home"))
        if self.show_close:
            controls.append(
                Button(label=chrome.close, on_click=self._close, key="__nav_close", style=ActionStyle.SECONDARY)
            )
        nodes.append(Row(tuple(controls)))
        return nodes

    async def _back(self, event: PressEvent) -> None:
        """Handle the Back control."""
        self.pop()

    async def _home(self, event: PressEvent) -> None:
        """Handle the Home control."""
        self.home()

    async def _close(self, event: PressEvent) -> None:
        """End the current presentation from its Close control."""
        event.finish_on_success()
