"""Schematic checks and file tools for the draft editor."""

from collections.abc import Iterator
from typing import TYPE_CHECKING

import squid_ui as ui
from squid.bot.submission import draft
from squid.core.i18n import tr
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import PressEvent, ScreenNode

if TYPE_CHECKING:
    from squid.bot.submission.ui.drafts import DraftWorkspace


class DraftSchematics:
    """Show evidence from the current revision and offer inference alongside its files."""

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.workspace = workspace
        ui.contribute(draft.checks, self.checks)
        ui.contribute(draft.file_tools, self.tools)

    def checks(self) -> Iterator[TextLike]:
        ws = self.workspace
        evidence = ws.evidence
        if evidence is None:
            yield tr(t"draft-check-failed = Schematic checks unavailable.")
            return
        if evidence.matching_builds:
            matches = ", ".join(f"#{identifier}" for identifier in evidence.matching_builds)
            yield tr(t"draft-check-duplicates = Possible duplicate · compare the schematic with {matches}.")
        for claim, other in evidence.conflicts:
            yield tr(t"draft-check-conflict = Check restrictions · {claim} conflicts with {other}.")
        if metrics := evidence.measurements:
            size = metrics.dimensions
            dimensions = f"{size.width} x {size.height} x {size.length}"
            count = metrics.block_count
            yield tr(t"draft-check-bounds = Schematic X x Y x Z · {dimensions} · {count} non-air blocks")
            if any(
                ws.answers.get(key) not in (None, value)
                for key, value in (
                    ("capture_width", size.width),
                    ("capture_height", size.height),
                    ("capture_depth", size.length),
                )
            ):
                yield tr(t"draft-check-size = Build dimensions differ. Check the selection and axis order.")

    def tools(self) -> Iterator[ScreenNode]:
        ws = self.workspace
        if any(file.kind == "schematic" for file in ws.attachments):
            yield ui.actions(
                ui.action(
                    tr(t"draft-inference-action = Infer from schematic"),
                    self.infer,
                    key="infer_schematic",
                ),
                key="draft-inference-actions",
                overflow="menu",
            )
        if ws.notice and ws.hallway_report is not None:
            yield ui.download(
                ws.hallway_report,
                label=tr(t"draft-hallway-download = Hallway candidates and block coordinates"),
                key="hallway-report",
            )

    async def infer(self, event: PressEvent) -> None:
        await event.acknowledge()
        await self.workspace.infer_schematic(event.transaction)
