"""Section overview shared by the draft editor and the saved-build editor.

Sections stay on the main message while their Edit buttons open a modal or a child screen
(see `squid.bot.submission.ui.sections`). Subclasses supply the workspace and own the final
action: submitting a draft, or reviewing and saving changes to a saved build.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.navigation.screen_input import ADD
from squid.bot.submission.ui.additions import Addition, EditorAdditions
from squid.bot.submission.ui.sections import (
    AnswerWorkspace,
    SectionEditorScreen,
    measures_volume,
    modal_chunks,
    present_chunk_form,
)
from squid.core.i18n import tr
from squid_i18n import Text, md_tr
from squid_ui.ext.discord import PressEvent, Request, Screen, ScreenNode, ScreenResultEvent


@dataclass(frozen=True)
class EditorSection:
    """A stable section key and its formatted heading and current values."""

    key: str
    text: ui.TextLike


class BuildEditorScreen[ResultT, WorkspaceT: AnswerWorkspace](Screen[ResultT]):
    """Keep all sections visible while editing one section at a time.

    /add puts catalogue choices and credits into the editor while `takes_additions` holds.
    """

    workspace: WorkspaceT

    def __init__(self, workspace: WorkspaceT) -> None:
        self.workspace = workspace
        self.additions = EditorAdditions(workspace)

    @property
    def addition_target(self) -> ui.TextLike:
        """Names this editor in /add suggestions and replies."""
        raise NotImplementedError

    @property
    def takes_additions(self) -> bool:
        return self.workspace.editable

    def add_hint(self) -> ui.TextLike | None:
        """Point to /add and the fields it fills, while this editor takes additions."""
        if not self.takes_additions or not (fields := self.additions.fields()):
            return None
        add = self.mention("add")
        names = Text.join(", ", (field.label for field in fields))
        return md_tr(t"draft-editor-add-hint = Use {add} for {names}.")

    def command_input(self, command: sd.ScreenCommand) -> sd.CommandInput[Addition] | None:
        if command is not ADD or not self.takes_additions or not self.additions.fields():
            return None
        return sd.CommandInput(self.addition_target, self.additions.suggest, self._add)

    async def _add(self, event: ui.ActionEvent[Request], addition: Addition) -> None:
        if not self.takes_additions:
            target = self.addition_target
            await event.notice(tr(t"editor-add-unavailable = {target} isn't open for editing right now."))
            return
        await self.additions.add(event, addition, self.addition_target)

    def section_overview(self, sections: Sequence[EditorSection]) -> list[ScreenNode]:
        return [
            ui.cluster(
                ui.paragraph(section.text),
                ui.action_row(
                    ui.action(
                        tr(t"draft-editor-edit = Edit"),
                        partial(self._edit_section, section.key),
                        key="edit",
                    )
                ),
                scope=section.key,
            ).unbreakable()
            for section in sections
        ]

    async def _edit_section(self, section_id: str, event: PressEvent) -> None:
        """Open the section's modal, or its own editor message if a modal cannot hold it."""
        section = self.workspace.section(section_id)
        if section is None:
            return
        chunks = modal_chunks(section)
        if (
            len(chunks) == 1
            and len(chunks[0].fields) == len(section.fields)
            and not measures_volume(self.workspace, section)
        ):
            await present_chunk_form(self.workspace, chunks[0], event)
            return
        await self.workspace.load_options(section.fields)
        await self.open_tool(event, SectionEditorScreen(self.workspace, section_id))

    async def open_tool(self, event: PressEvent, tool: Screen[None]) -> None:
        """Attach a child that works directly with the open editor."""
        await self.open_child(event, tool, on_result=self._child_closed)

    async def _child_closed(self, event: ScreenResultEvent[None]) -> None:
        """Child editors share state with the overview; closing needs no additional save."""
