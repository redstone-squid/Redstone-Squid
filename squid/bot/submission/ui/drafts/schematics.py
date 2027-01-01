"""Schematic checks and file tools for the draft editor."""

import logging
from collections.abc import Iterator
from typing import override

import anyio
from anyio.abc import TaskStatus

import squid_ui as ui
from squid.bot.submission import draft
from squid.bot.submission.ui.drafts.workspace import DraftWorkspace
from squid.core.i18n import tr
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid_reactivity import transaction
from squid_ui.content.text import TextLike
from squid_ui.ext.discord import PressEvent, ScreenNode

logger = logging.getLogger(__name__)

_POLL_SECONDS = 2
_READING_LIMIT_SECONDS = 180


class SchematicFill(ui.ManagedService):
    """Fill in empty answers from a schematic added to the panel, once a worker has analysed it.

    If the panel closes first, or the analysis takes too long, "Infer from schematic" beside the
    files does the same.
    """

    reading: bool = ui.state(False)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.workspace = workspace

    @override
    async def run(self, *, task_status: TaskStatus[None]) -> None:
        task_status.started()
        while True:
            await self.workspace.schematic_added.wait()
            self.workspace.schematic_added.clear()
            self.reading = True
            try:
                with anyio.move_on_after(_READING_LIMIT_SECONDS):
                    if await self._analysed():
                        with transaction() as tx:
                            await self.workspace.infer_schematic(tx)
            except Exception:
                # Keep reading schematics added later; "Infer from schematic" can retry this one.
                logger.exception("Could not fill draft %s from its schematic", self.workspace.draft_id)
            finally:
                self.reading = False

    async def _analysed(self) -> bool:
        """Wait for the main schematic's analysis; False when it has none to wait for."""
        ws = self.workspace
        while True:
            schematics = (await ws.application()).submission_schematics
            files = [file for file in await schematics.list(ws.draft_id) if not file.discarded]
            main = next((file for file in files if file.primary or len(files) == 1), None)
            if main is None or main.state not in {DraftSchematicState.UPLOADING, DraftSchematicState.PENDING}:
                return main is not None and main.state is DraftSchematicState.READY
            await anyio.sleep(_POLL_SECONDS)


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
        if evidence.too_new:
            component = evidence.too_new.component.replace("_", " ")
            release = evidence.too_new.release
            yield tr(t"draft-check-versions = Check versions · {component} needs Java {release} or later.")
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
                ),
                overflow="menu",
            )
        if ws.notice and ws.hallway_report is not None:
            yield ui.download(
                ws.hallway_report,
                label=tr(t"draft-hallway-download = Hallway candidates and block coordinates"),
            )

    async def infer(self, event: PressEvent) -> None:
        await event.acknowledge()
        await self.workspace.infer_schematic(event.transaction)
