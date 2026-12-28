"""A draft's files, and how its schematic is shared."""

from collections.abc import Sequence
from functools import partial
from typing import Any, override
from uuid import UUID

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.submission import draft
from squid.bot.submission.ui.drafts.schematics import DraftSchematics
from squid.bot.submission.ui.drafts.workspace import EDITABLE_PHASES, DraftWorkspace
from squid.bot.submission.ui.sections import (
    DETAIL_SESSION,
    FILES_SECTION,
    EditorSection,
    SectionAnswers,
    closed_detail,
    done_row,
    modal_chunks,
    present_chunk_form,
)
from squid.core.i18n import tr
from squid.core.schematics.domain.formats import format_from_filename
from squid.core.schematics.domain.models import SchematicFormat
from squid.core.submissions.application.intake import SuppliedAttachment
from squid.core.submissions.domain.intake import IntakeStatus
from squid_i18n import Text, md_tr
from squid_ui.content.text import TextLike, md
from squid_ui.ext.discord import (
    PressEvent,
    Request,
    ResponseSpec,
    Screen,
    ScreenNode,
)
from squid_ui.ext.discord.modal import FileField

MAX_FILES_PER_UPLOAD = 4
"""Files accepted by one Add files modal, matching the four file options of /submit."""


class FilesEditorScreen(Screen[None]):
    """A private message for the draft's files and how its schematic is shared."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, session=DETAIL_SESSION)
    selected_file: str | None = ui.state(None)

    def __init__(self, workspace: DraftWorkspace) -> None:
        self.workspace = workspace
        self.install(partial(DraftSchematics, workspace))

    @override
    def render(self) -> tuple[ScreenNode, ...]:
        ws = self.workspace
        if (closed := closed_detail(self, ws)) is not None:
            return closed
        files = ws.attachments
        selected = next((item for item in files if str(item.id) == self.selected_file), None)
        children: list[Any] = [ui.heading(tr(t"draft-editor-files-heading = Files"))]
        if ws.notice:
            children.append(ui.status(ws.notice, tone=ui.Tone.WARNING))
        schematic_count = sum(item.kind == "schematic" for item in files)
        if schematic_count > 1:
            children.append(
                ui.paragraph(
                    tr(
                        t"draft-editor-main-schematic-help = Choose which schematic to use for this build's preview and schematic tools. Select that file below, then choose Use as main schematic."
                    )
                )
            )
        if len(files) > 1:
            editable = ws.phase in EDITABLE_PHASES
            children.append(
                widgets.collection_view(
                    *(
                        widgets.CollectionRow(
                            ui.bullet(_file_line(item, editable=editable), key=str(item.id)),
                            (ui.choice(item.filename, key=str(item.id)),),
                        )
                        for item in files
                    ),
                    key="file",
                    page_size=5,
                    selected=self.selected_file,
                    detail=self._file_actions(selected, schematic_count) if selected else None,
                    on_change=self._select_file,
                    placeholder=tr(t"draft-editor-choose-file = Choose a file to manage…"),
                )
            )
            if editable and (warning := _bedrock_warning(files)):
                children.append(ui.note(warning))
        else:
            children.append(ui.paragraph(files_text(ws, heading=False)))
            if files:
                children.append(self._file_actions(files[0], schematic_count))
        for tools in ui.use(draft.file_tools):
            children.extend(tools())
        if (sharing := ws.section(FILES_SECTION)) is not None:
            lines = SectionAnswers(ws).lines(sharing.fields, show_empty=True)
            children.append(
                ui.cluster(
                    ui.paragraph(Text.join("\n", lines)),
                    ui.action_row(
                        ui.action(
                            tr(t"draft-editor-edit-sharing = Edit sharing"),
                            partial(self._edit_sharing, sharing),
                            key="edit_sharing",
                        )
                    ),
                    key="sharing",
                ).unbreakable()
            )
        children.extend(
            (
                ui.divider().keep_with_next(),
                done_row(
                    self._done,
                    ui.action(tr(t"draft-editor-add-files = Add files"), self._add_files, key="add_files"),
                    *ws.history_actions(),
                ),
            )
        )
        return (ui.section(*children, accent=ui.AccentRole.BRAND),)

    def _file_actions(self, selected: SuppliedAttachment, schematic_count: int) -> ScreenNode:
        return ui.actions(
            selected.source is not None
            and selected.status is IntakeStatus.PENDING
            and ui.action(
                tr(t"draft-editor-use-file = Use this file"), partial(self._use_file, selected.id), key="use_file"
            ),
            ui.action(
                tr(t"draft-editor-replace-file = Replace"), partial(self._replace_file, selected.id), key="replace_file"
            ),
            ui.action(
                tr(t"draft-editor-remove-file = Remove"),
                partial(self._remove_file, selected.id),
                key="remove_file",
                tone=ui.Tone.DANGER,
            ),
            selected.kind == "schematic"
            and selected.status is IntakeStatus.READY
            and schematic_count > 1
            and ui.action(
                tr(t"draft-editor-main-schematic = Use as main schematic"),
                partial(self._make_main_schematic, selected.id),
                key="main_schematic",
            ),
            key="file-actions",
            overflow="menu",
        )

    async def _edit_sharing(self, sharing: EditorSection, event: PressEvent) -> None:
        await present_chunk_form(self.workspace, modal_chunks(sharing)[0], event)

    async def _select_file(self, event: ui.ChoiceEvent) -> None:
        self.selected_file = event.selected[0] if event.selected else None

    async def _add_files(self, event: PressEvent) -> None:
        await present_add_files(self.workspace, event)

    def _has_file(self, file_id: UUID) -> bool:
        return any(item.id == file_id for item in self.workspace.attachments)

    async def _remove_file(self, file_id: UUID, event: PressEvent) -> None:
        if self._has_file(file_id):
            await self.workspace.remove_file(file_id)
            self.selected_file = None

    async def _use_file(self, file_id: UUID, event: PressEvent) -> None:
        if self._has_file(file_id):
            await event.acknowledge()
            await self.workspace.use_file(file_id)

    async def _make_main_schematic(self, file_id: UUID, event: PressEvent) -> None:
        if self._has_file(file_id):
            await self.workspace.make_main_schematic(file_id)

    async def _replace_file(self, file_id: UUID, event: PressEvent) -> None:
        if not self._has_file(file_id):
            return

        revision = self.workspace.draft.snapshot.revision

        async def supplied(event: ui.SubmitEvent) -> None:
            source = event.values.get("file")
            if isinstance(source, ui.forms.UploadedFile):
                new_id = await self.workspace.replace_file(file_id, source, base_revision=revision)
                if new_id is not None:
                    self.selected_file = str(new_id)

        await event.present_form(
            ui.forms.FormSpec[Request[Any, Any]](
                tr(t"draft-editor-replace-title = Replace file"),
                (FileField(key="file", label=tr(t"draft-editor-replacement-label = New file"), minimum=1, maximum=1),),
            ),
            key="replace-file",
            on_submit=supplied,
        )

    async def _done(self, event: PressEvent) -> None:
        self.complete(event, None)


def files_text(ws: DraftWorkspace, *, files: Sequence[SuppliedAttachment] | None = None, heading: bool = True) -> Text:
    """List each file with its kind, adding a status only when the file needs attention.

    While the draft can change, warn about Bedrock files, which the engine partly misreads.
    """
    lines: list[TextLike] = [md_tr(t"draft-editor-files-title = **Files**")] if heading else []
    editable = ws.phase in EDITABLE_PHASES
    if files is None:
        files = ws.attachments
    if not files:
        lines.append(
            md_tr(
                t"draft-editor-files-empty = *No files yet. Add your schematic and any images or videos.*",
            )
            if editable
            else md_tr(t"draft-editor-files-none = *No files.*")
        )
    lines.extend(_file_line(item, editable=editable) for item in files)
    if editable and (warning := _bedrock_warning(files)):
        lines.append(warning)
    return Text.join("\n", lines)


def _file_line(item: SuppliedAttachment, *, editable: bool) -> Text:
    kind = {
        "schematic": tr(t"draft-editor-file-kind-schematic = Schematic"),
        "image": tr(t"draft-editor-file-kind-image = Image"),
        "video": tr(t"draft-editor-file-kind-video = Video"),
    }.get(item.kind, tr(t"draft-editor-file-kind-unknown = Unsupported file type"))
    status: TextLike | None
    match item.status:
        case IntakeStatus.READY:
            status = None
        case IntakeStatus.FAILED if editable:
            status = tr(t"draft-editor-file-failed = Upload failed. Replace or remove it.")
        case IntakeStatus.FAILED:
            status = tr(t"draft-editor-file-failed-final = Upload failed")
        case _ if item.source is not None and editable:
            status = tr(t"draft-editor-file-not-added = Not added yet. Choose it under Files and sharing to use it.")
        case _ if item.source is not None:
            status = tr(t"draft-editor-file-not-used = Not used")
        case _:
            status = tr(t"draft-editor-file-uploading = Uploading…")
    # Escaped text, not a code span: Discord shows escape backslashes inside code spans literally.
    parts: list[TextLike] = [md(t"**{item.filename}**"), kind]
    if status is not None:
        marker = ui.Tone.WARNING.status_marker if item.status is IntakeStatus.FAILED else ""
        parts.append(Text(t"{marker}{status}"))
    return Text.join(" · ", parts)


def _bedrock_warning(files: Sequence[SuppliedAttachment]) -> Text | None:
    if any(format_from_filename(item.filename) is SchematicFormat.MCSTRUCTURE for item in files):
        warning = tr(
            t"draft-editor-bedrock-file = Bedrock files may show some blocks in the wrong state. "
            t"Upload a .litematic or .schem if you have one."
        )
        return Text(t"{ui.Tone.WARNING.status_marker}{warning}")
    return None


async def present_add_files(ws: DraftWorkspace, event: PressEvent) -> None:
    """Show a modal accepting up to MAX_FILES_PER_UPLOAD files and attach them to the draft."""

    revision = ws.draft.snapshot.revision

    async def supplied(event: ui.SubmitEvent) -> None:
        uploaded = event.values.get("files")
        files = uploaded if isinstance(uploaded, tuple) else (uploaded,) if uploaded is not None else ()
        await ws.add_files(
            tuple(item for item in files if isinstance(item, ui.forms.UploadedFile)), base_revision=revision
        )

    await event.present_form(
        ui.forms.FormSpec[Request[Any, Any]](
            tr(t"draft-editor-add-files = Add files"),
            (
                FileField(
                    key="files",
                    label=tr(t"draft-editor-files-label = Schematic, images, or videos"),
                    minimum=1,
                    maximum=MAX_FILES_PER_UPLOAD,
                ),
            ),
        ),
        key="add-files",
        on_submit=supplied,
    )
