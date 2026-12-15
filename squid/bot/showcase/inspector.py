"""Small on-demand snapshots of the same state and plan the showcase actually uses."""

from datetime import UTC, datetime

import squid_ui as ui
from squid.bot.ui import tr
from squid_ui.ext.discord import Request, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target


class InspectablePanel(Screen):
    policy = ResponseSpec(audience="public", live_updates=True)
    inspection: ui.TextLike = ui.state("")

    def inspection_state(self) -> str:
        """Describe this panel's meaningful application state without mutating it."""
        return ""

    def inspector(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        controls = ui.actions(
            ui.action(
                tr(t"layout-inspector-refresh-inspector = Refresh inspector")
                if self.inspection
                else tr(t"layout-inspector-inspect = Inspect"),
                self._inspect,
                key="inspect",
            ),
            *(
                (
                    ui.action(
                        tr(t"layout-inspector-hide-inspector = Hide inspector"),
                        self._hide_inspector,
                        key="hide-inspector",
                    ),
                )
                if self.inspection
                else ()
            ),
            key="inspection-actions",
            overflow="menu",
        )
        if not self.inspection:
            return controls
        return ui.section(
            ui.paragraph(self.inspection),
            controls,
            title=ui.heading(tr(t"layout-inspector-developer-snapshot = Developer snapshot")),
        )

    async def _inspect(self, event: ui.PressEvent[Request]) -> None:
        root = event.context.root
        report = None if root is None or root.plan is None else root.plan.report
        events = () if report is None else report.events
        decisions = "\n".join(f"• {item.code}: {item.message}" for item in events) or "No layout adaptations recorded."
        source = type(self).__module__.replace(".", "/") + ".py"
        stamp = datetime.now(UTC).strftime("%H:%M:%S UTC")
        self.inspection = ui.md(
            t"Captured at {stamp}. Refresh after an interaction to compare.\n"
            t"{self.inspection_state()}\n\n"
            t"Latest committed layout before this press:\n{decisions[:900]}\n\n"
            t"Source: `{source}` · `{type(self).__name__}`"
        )

    async def _hide_inspector(self, event: ui.PressEvent[Request]) -> None:
        self.inspection = ""
