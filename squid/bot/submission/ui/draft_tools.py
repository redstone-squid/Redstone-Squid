"""Advisory checks and tools for the editable draft overview."""

from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.core.i18n import tr
from squid_ui.content.text import TextLike

if TYPE_CHECKING:
    from squid.bot.submission.ui.drafts import DraftWorkspace

draft_checks = sl.ExtensionPoint[Callable[[], Iterable[TextLike]]]("draft checks")
draft_file_tools = sl.ExtensionPoint[Callable[[], Iterable[sd.ScreenNode]]]("draft file tools")


class DraftSchematics:
    """Show evidence from the current revision and offer inference alongside its files."""

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.workspace = workspace
        sl.contribute(draft_checks, self.checks)
        sl.contribute(draft_file_tools, self.tools)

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

    def tools(self) -> Iterator[sd.ScreenNode]:
        ws = self.workspace
        if any(file.kind == "schematic" for file in ws.attachments):
            yield sl.actions(
                sl.action(
                    tr(t"draft-inference-action = Infer from schematic"),
                    self.infer,
                    key="infer_schematic",
                ),
                key="draft-inference-actions",
                overflow="menu",
            )
        if ws.notice and ws.hallway_report is not None:
            yield sl.download(
                ws.hallway_report,
                label=tr(t"draft-hallway-download = Hallway candidates and block coordinates"),
                key="hallway-report",
            )

    async def infer(self, event: sd.PressEvent) -> None:
        await event.acknowledge()
        await self.workspace.infer_schematic(event.transaction)
